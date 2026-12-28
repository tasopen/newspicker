"""@editor: 台本生成エージェント

収集記事リストを受け取り、Gemini でラジオ台本（日本語）を生成する。
podcast_meta.yml のテンプレートに従い、任意のニュースカテゴリに対応。
"""
import glob
import os
import random
import re
import time
from datetime import date, datetime, timedelta, timezone

import yaml
from google import genai
from google.genai import types

from agents.gemini_client import (
    create_client,
    get_status_code,
    is_key_fallback_error,
    paid_api_key,
)
from agents.scout import Article

# リトライ対象のHTTPステータスコード
_RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}

# 恒久的エラーとして即時失敗するステータスコード
_PERMANENT_STATUS_CODES = {400, 401, 403, 404}

# エピソードファイル名（2026-11-16_051805.srt / .mp3）
_EPISODE_NAME_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})_\d{6}\.(?:srt|mp3)$")

# 重複回避で参照する過去エピソードの既定日数（config/podcast_meta.yml の dedupe_days）
DEFAULT_DEDUPE_DAYS = 6


def _is_retryable_exception(e: Exception) -> bool:
    """例外がリトライ可能か判定する。"""
    status_code = getattr(e, "code", None) or getattr(e, "status_code", None)
    if status_code is not None:
        if status_code in _PERMANENT_STATUS_CODES:
            return False
        if status_code in _RETRYABLE_STATUS_CODES:
            return True
        if 400 <= status_code < 500:
            return False
        if status_code >= 500:
            return True
    exc_name = type(e).__name__
    return any(x in exc_name for x in ("Timeout", "Deadline", "Connection", "Retry"))


def _get_status_code(e: Exception) -> int | None:
    return getattr(e, "code", None) or getattr(e, "status_code", None)


def _load_meta(meta_path: str = "config/podcast_meta.yml") -> dict:
    with open(meta_path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _parse_episode_date(filename: str) -> date | None:
    """2026-11-16_051805.srt -> date(2026, 11, 16)。解析できなければ None。"""
    m = _EPISODE_NAME_RE.match(os.path.basename(filename))
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def today_jst() -> date:
    """日本時間の今日の日付。"""
    return datetime.now(timezone(timedelta(hours=9))).date()


def recent_srt_paths(
    episodes_dir: str = "docs/episodes",
    days: int = DEFAULT_DEDUPE_DAYS,
    today: date | None = None,
) -> list[str]:
    """直近 days 日分（今日から days 日前まで、当日は除く）の SRT を新しい順で返す。

    ファイル名の日付（YYYY-MM-DD_HHMMSS）で判定するため、
    実体が Releases へ退避されていても docs に残っている分だけを対象にできる。
    """
    if days <= 0:
        return []
    today = today or today_jst()
    cutoff = today - timedelta(days=days)
    dated: list[tuple[date, str, str]] = []
    for path in glob.glob(os.path.join(episodes_dir, "*.srt")):
        d = _parse_episode_date(path)
        if d is None or d < cutoff or d >= today:
            continue
        dated.append((d, os.path.basename(path), path))
    dated.sort(reverse=True)
    return [path for _, _, path in dated[:days]]


def _load_recent_srt(episodes_dir: str = "docs/episodes", days: int = DEFAULT_DEDUPE_DAYS) -> str:
    """過去 days 日分の放送SRTファイルからテキスト部分を抽出して返す。"""
    srt_files = recent_srt_paths(episodes_dir, days)
    if not srt_files:
        return ""
    past_texts: list[str] = []
    for srt_path in srt_files:
        try:
            with open(srt_path, encoding="utf-8") as f:
                content = f.read()
            # SRT形式からテキスト行のみ抽出（番号行・タイムスタンプ行・空行を除去）
            lines = []
            for line in content.splitlines():
                line = line.strip()
                if not line:
                    continue
                if re.match(r'^\d+$', line):
                    continue
                if re.match(r'\d{2}:\d{2}:\d{2},\d{3}\s*-->\s*\d{2}:\d{2}:\d{2},\d{3}', line):
                    continue
                lines.append(line)
            filename = os.path.basename(srt_path)
            date_label = filename.replace('.srt', '')
            past_texts.append(f"[{date_label}]\n" + "\n".join(lines))
        except Exception as e:  # noqa: BLE001
            print(f"[editor] Warning: failed to read {srt_path}: {e}")
    count = len(past_texts)
    print(f"[editor] Loaded {count} past SRT(s) (last {days} day(s)) for duplicate avoidance")
    return "\n\n".join(past_texts)



def _build_thinking_config(meta: dict) -> types.ThinkingConfig | None:
    """editor_thinking_level から ThinkingConfig を組み立てる。不正値は無視。"""
    level = str(meta.get("editor_thinking_level", "") or "").strip().upper()
    if not level:
        return None
    valid = {e.value for e in types.ThinkingLevel}
    if level not in valid:
        print(
            f"[editor] WARNING: invalid editor_thinking_level={level!r}; ignoring",
            flush=True,
        )
        return None
    return types.ThinkingConfig(thinking_level=level)


def enrich_articles_with_grounding(articles: list[Article], meta: dict) -> list[Article]:
    """needs_grounding の記事だけを Grounding Search で補強し fact_sheet を付与する。

    失敗しても例外を投げず、RSS 概要のみで台本生成を続行できるようにする。
    """
    targets = [a for a in articles if a.needs_grounding]
    if not targets:
        return articles

    model_id = meta.get("grounding_model", "gemini-helium")
    try:
        api_key = paid_api_key()
    except RuntimeError as e:
        print(f"[editor][grounding] skipped: {e}", flush=True)
        return articles

    client = create_client(api_key)
    thinking = _build_thinking_config(meta)

    for i, a in enumerate(targets):
        prompt = (
            "以下のニュース記事について、Web検索で事実を確認し、"
            "日本語の簡潔なファクトシートを作成してください。\n"
            "・重要な事実・数値・正式名称・日付を箇条書きでまとめる\n"
            "・推測や未確認の情報は書かない\n"
            "・確認できた情報の出典URLを併記する\n"
            "・200〜400字程度\n\n"
            f"タイトル: {a.title}\n"
            f"URL: {a.url}\n"
            f"ソース: {a.source}\n"
            f"概要: {a.summary}"
        )
        try:
            config = types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())],
                max_output_tokens=2048,
            )
            if thinking is not None:
                config.thinking_config = thinking
            response = client.models.generate_content(
                model=model_id,
                contents=prompt,
                config=config,
            )
            text = (response.text or "").strip()
            if text:
                a.fact_sheet = text
                print(
                    f"[editor][grounding] article={i+1} chars={a.clean_summary_len} "
                    f"-> fact_sheet={len(text)} chars",
                    flush=True,
                )
            else:
                print(
                    f"[editor][grounding] article={i+1} empty response; continuing without fact sheet",
                    flush=True,
                )
        except Exception as e:  # noqa: BLE001
            print(
                f"[editor][grounding] article={i+1} FAILED: {type(e).__name__}: {e}; "
                "continuing without fact sheet",
                flush=True,
            )
    return articles


def generate_headline_and_body(articles: list[Article], meta_path: str = "config/podcast_meta.yml") -> tuple[str, str]:
    """
    記事リストからPodcast台本のヘッドラインと本文を別々に生成して返す。
    Returns (headline, body)
    """
    meta = _load_meta(meta_path)
    model_id = meta.get("editor_model", "gemini-helium")
    tts_model = meta.get("tts_model","gemini-3.8-flash-lite-tts")

    # Stage 1: 概要が短い記事だけ Grounding Search でファクトシートを補強
    enrich_articles_with_grounding(articles, meta)

    # Stage 2: 台本生成のキー候補（無料キー主系 → 有料キーフォールバック）
    key_candidates: list[tuple[str, str]] = []
    free_key = os.environ.get("GEMINI_API_KEY_FREE", "").strip()
    paid_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if free_key:
        key_candidates.append(("free", free_key))
    if paid_key:
        key_candidates.append(("paid", paid_key))
    if not key_candidates:
        raise RuntimeError("GEMINI_API_KEY が設定されていません。")

    thinking_config = _build_thinking_config(meta)

    # メタデータからプロンプトテンプレートを展開
    category = meta.get("category", "Technology")
    short_title = meta.get("short_title", meta.get("title", "ニュース"))
    
    # 当日の日付を JST で取得 (例: 7月27日)
    jst = timezone(timedelta(hours=9))
    now = datetime.now(jst)
    date_str = f"{now.month}月{now.day}日"
    
    persona = meta.get("prompt_persona", "あなたは{category}専門のラジオパーソナリティです。").format(
        category=category, short_title=short_title
    )
    greeting = meta.get("prompt_greeting", "おはようございます、{short_title} です。").format(
        category=category, short_title=short_title, date=date_str
    )

    def _format_article(i: int, a: Article) -> str:
        block = f"【記事{i+1}】\nタイトル: {a.title}\nソース: {a.source}\n概要: {a.summary}"
        if a.fact_sheet:
            block += f"\n補足ファクト（Web検索で確認済み）:\n{a.fact_sheet}"
        return block

    articles_text = "\n\n".join(
        _format_article(i, a) for i, a in enumerate(articles)
    )

    # 過去SRTを参照して重複回避（保持日数は podcast_meta.yml の dedupe_days）
    try:
        dedupe_days = max(0, int(meta.get("dedupe_days", DEFAULT_DEDUPE_DAYS)))
    except (TypeError, ValueError):
        dedupe_days = DEFAULT_DEDUPE_DAYS
    test_output_root = os.environ.get("TEST_OUTPUT_PATH")
    episodes_dir = f"{test_output_root}/episodes" if test_output_root else "docs/episodes"
    past_srt_text = _load_recent_srt(episodes_dir=episodes_dir, days=dedupe_days)
    past_srt_section = ""
    if past_srt_text:
        past_srt_section = f"""\n【過去の放送内容（参考）】\n以下は過去の放送で取り上げた内容です。これらと重複する記事は除外するか、続報がある場合のみ簡潔に触れる程度にしてください。\n{past_srt_text}\n"""

    default_prompt_template = f"""{persona}
以下のニュース記事をもとに、日本語のポッドキャスト台本を生成してください。

【要件】
- **ヘッドライン**: 「{greeting}」から始め、その日のニュースのヘッドラインを1〜2文で手短に紹介してください。
- **本文**: 各記事について、提供された概要をもとに、リスナーが内容を深く理解できるよう、背景情報や重要性を補足しながら、それぞれ300〜400字程度の詳細な解説を加えてください。{tts_model} で読み上げます。一般的な漢字やよく知られた語はそのまま読める前提で、ふりがなは必要最小限にしてください。
- **ふりがな・読み上げルール**:
  - 新しい・珍しい固有名詞、海外企業名や人名など、誤読の可能性が高いものにだけ、「漢字（よみ）」または「英語（よみ）」形式でふりがなを付けてください。
  - 新しい・珍しい固有名詞、海外企業名や人名など、誤読の可能性が高いものにだけ、初出時のみ「漢字（よみ）」または「英語（よみ）」形式でふりがなを付けてください。
  - 一般名詞や既知の用語にはふりがなを付けないでください。
  - 括弧「()」または「（）」は、ふりがな表示以外の用途に使用しないでください。説明・訳語・英語・略語・注釈のために括弧を使わないでください。
  - 括弧内の内容は、ひらがなまたはカタカナだけで表してください。英語・拼音・略語・コロンを含む書き方（例: 「名称（よみ：Reading）」）は絶対に使わないでください。必ず「名称（よみ）」のように、単純な読みだけを入れてください。
  - ラジオであることを考慮し、重複したふりがなや複雑な括弧書きは避け、読みやすい名称一つに統一してください。
- **構成**:
  - 重要な記事から順に紹介してください。
  - 各記事の解説の冒頭には、ニュースソース名を短く入れてください。
  - 記事から次の記事に移る際には、自然なつなぎの言葉を入れてください。
  - 最後にエンディングとして、「本日の{short_title}は以上です。また明日お会いしましょう」で締めくくってください。
- **重複回避**: 過去の放送内容が参考として提供されている場合、すでに取り上げた話題と実質的に同じ内容の記事は省略してください。
- **補足ファクト**: 記事に「補足ファクト（Web検索で確認済み）」が付いている場合は、その内容を優先して正確に反映し、書かれていない数値・固有名詞を創作しないでください。
- **出力形式**: 以下のフォーマットで出力してください。
ヘッドライン:
（ここにヘッドライン）
本文:
（ここに本文）
{past_srt_section}
【本日の記事】
{articles_text}
"""

    editor_prompt_template = meta.get("editor_prompt_template", default_prompt_template)
    prompt = editor_prompt_template.format(
        persona=persona,
        greeting=greeting,
        tts_model=tts_model,
        short_title=short_title,
        past_srt_section=past_srt_section,
        articles_text=articles_text,
    )

    last_exception: Exception | None = None
    response = None

    for tier, api_key in key_candidates:
        client = create_client(api_key)
        max_attempts = 2 if tier == "free" else 3
        for attempt in range(1, max_attempts + 1):
            attempt_started = time.perf_counter()
            print(f"[editor] API START tier={tier} attempt={attempt}", flush=True)
            try:
                gen_config = types.GenerateContentConfig(
                    temperature=0.7,
                    max_output_tokens=12288,
                )
                if thinking_config is not None:
                    gen_config.thinking_config = thinking_config
                response = client.models.generate_content(
                    model=model_id,
                    contents=prompt,
                    config=gen_config,
                )
                elapsed = time.perf_counter() - attempt_started
                print(
                    f"[editor] API END tier={tier} attempt={attempt} elapsed={elapsed:.1f}s",
                    flush=True,
                )

                # finish_reason をログに出力
                if response.candidates:
                    finish_reason = response.candidates[0].finish_reason
                    print(f"[editor] API finish_reason={finish_reason}", flush=True)
                    if str(finish_reason).endswith("MAX_TOKENS"):
                        print(
                            "[editor] WARNING: finish_reason=MAX_TOKENS; output may be truncated",
                            flush=True,
                        )

                response_text = response.text
                if response_text is not None:
                    break  # 成功

                # response.text が None の場合
                reason = response.candidates[0].finish_reason if response.candidates else "No candidates"
                print(
                    f"[editor] API ERROR tier={tier} attempt={attempt} elapsed={elapsed:.1f}s "
                    f"finish_reason={reason}",
                    flush=True,
                )

            except Exception as e:
                elapsed = time.perf_counter() - attempt_started
                last_exception = e
                status_code = get_status_code(e)
                status_str = f" status_code={status_code}" if status_code else ""
                print(
                    f"[editor] API ERROR tier={tier} attempt={attempt} elapsed={elapsed:.1f}s"
                    f"{status_str} {type(e).__name__}",
                    flush=True,
                )

                if not _is_retryable_exception(e):
                    print("[editor] Non-retryable error, aborting.", flush=True)
                    raise

                if tier == "free" and is_key_fallback_error(e):
                    # 429 は即フォールバック、5xx/タイムアウトは1回だけ再試行してから切替
                    if status_code == 429 or attempt >= max_attempts:
                        print(
                            f"[editor] fallback to paid key reason={status_code or type(e).__name__}",
                            flush=True,
                        )
                        break

            # リトライ処理
            if attempt < max_attempts:
                # 指数バックオフ + jitter
                if attempt == 1:
                    wait = 2.0 + random.uniform(0, 1.0)
                else:
                    wait = 5.0 + random.uniform(0, 1.0)
                print(
                    f"[editor] retrying tier={tier} attempt={attempt + 1} wait={wait:.1f}s",
                    flush=True,
                )
                time.sleep(wait)

        if response is not None and response.text is not None:
            break  # このキーで成功

    # 最終結果の確認
    if response is None or response.text is None:
        error_msg = "Gemini API failed after all attempts"
        if last_exception:
            error_msg += f": {last_exception}"
        print("[editor] API FAILED", flush=True)
        raise RuntimeError(error_msg)

    print(f"[editor] Raw script from API:\n---\n{response.text}\n---")
    script = response.text.strip()
    # ヘッドラインと本文を抽出
    headline = ""
    body = ""
    if script.startswith("ヘッドライン:"):
        parts = script.split("本文:", 1)
        if len(parts) == 2:
            headline = parts[0].replace("ヘッドライン:", "").strip()
            body = parts[1].strip()
        else:
            headline = script.strip()
    else:
        headline = script[:150].strip()
        body = script.strip()
    print(f"[editor] Headline: {headline[:80]}...")
    print(f"[editor] Body: {len(body)} chars")
    
    # 期待される締め文言が含まれているかチェックし、途切れている場合に警告を出す
    expected_closing = "また明日お会いしましょう"
    if expected_closing not in body:
        print(f"[editor] WARNING: The script seems to be truncated. Expected closing phrase '{expected_closing}' not found.")
        
    return headline, body


if __name__ == "__main__":
    from agents.scout import collect
    articles = collect()
    headline, body = generate_headline_and_body(articles)
    print(f"Headline: {headline}")
    print(f"Body: {body}")