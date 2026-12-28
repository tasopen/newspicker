# newspicker — 多言語 RSS Podcast Generator

複数の言語からなる最新のニュース（AI、技術、自動車など）を RSS から自動収集・日本語で要約・音声化して、GitHub Pages 上で Podcast として配信するシステムです。RSS と Gemini Grounding Search を活用した自動メンテナンス機能を備えています。

サンプルとして AI 関連のニュースを集めた Podcast、[朝刊ワールドAIニュース](https://tasopen.github.io/newspicker/index.html) を公開しています：

## 🏗 アーキテクチャ

```
毎朝 5:17 JST
    │
    ├─ cron-job.org ──→ workflow_dispatch（正確な時刻で起動）
    └─ GitHub cron  ──→ schedule '47 20 * * *'（05:47 JST・遅延するが保険として残す）
    │
    ├─ 同日エピソード存在チェック（feed.xml を grep）
    │     既にあれば全ステップを skip（二重生成を防止）
    │     schedule が 05:30 JST より前に届いた場合は前日分の遅延到着とみなし skip
    │
    ├─ backfill_srts.py → Releases から直近 dedupe_days 日分の SRT を復元
    │
    ├─ @scout    agents/scout.py   → 多言語 RSS (日・中・英) → 上位 7 記事
    │                                 feed ごとに timeout 15s（sources.yml で変更可）
    │                                 [scout] / [timing] ログ
    │
    ├─ @editor   agents/editor.py  → Gemini 3 Flash → カテゴリ別・動的台本生成
    │                                 API timeout: 120s / retry: max 3
    │                                 [timing] / [editor] ログ
    │
    ├─ @voice    agents/voice.py   → Gemini TTS → MP3 & SRT (字幕)
    │                                 tts_style を speech_metadata.style で指定
    │                                 API timeout: 120s / retry: max 3
    │                                 segment単位の [timing] / [voice] ログ
    │
    ├─ @android  agents/android.py → Podcast RSS (feed.xml) 更新
    │                                 [timing] ログ
    │
    ├─ archive_episode.py → MP3/SRT を GitHub Releases へ退避
    │                       → feed.xml の URL 差し替え → コミット
    │
    └─ Pages ビルド確認 → 失敗・stuck なら再ビルドを要求
                       │
毎週日曜 12:00 JST
    └─ @maintenance scripts/maintain_feeds.py → Gemini Grounding Search
                                             → 生存確認・URL復旧・新規発見
```

### スケジュール遅延への対策

GitHub Actions の `schedule` イベントは、負荷が高い時間帯（特に毎時 0 分）に大幅に遅延します。実測では `0 19 * * *`（04:00 JST）の予定が **139〜414 分遅れ**（平均 235 分）で起動していました。

対策として二段構えにしています。

1. **cron-job.org から `workflow_dispatch` を叩く**（主系・時刻が正確・05:17 JST）
2. **GitHub cron を `47 20 * * *`（05:47 JST）で残す**（副系・毎時 0 分を回避）

主系と副系が同時刻に重ならないよう 30 分ずらしています。両方が発火しても、`concurrency: daily-podcast` による直列化と同日チェックで **1 日 1 エピソード**に収まります。

さらに、前日分の `schedule` が大幅に遅れて深夜（05:30 JST より前）に到着するケースがあるため、`schedule` イベントが 05:30 JST より前に届いた場合はガードステップで skip します（`workflow_dispatch` は時刻に関係なく実行）。これにより、遅延した前日分が主系より先に当日分を生成してしまうのを防ぎます。

## ⚙️ 独自の内容に変える手順

このテンプレートは、設定ファイルを書き換えるだけで別ジャンルの Podcast に流用できます。新しいテーマで使うときは、以下の順で変更すると手戻りが少なくなります。

1. **配信名と公開URLを決める**
   - GitHub リポジトリ名を変える場合は、この段階で変更
   - `config/podcast_meta.yml` の `base_url` を `https://<GitHubユーザー名>.github.io/<リポジトリ名>` に更新
   - `scripts/publish_to_github.py` は現在の Git 情報から owner/repo を自動判定するので、通常は追加修正不要
2. **番組メタ情報を変える**
   - `config/podcast_meta.yml` の `title`, `short_title`, `description`, `author`, `category` を更新
   - Apple Podcasts / Spotify 向けに `name` と `email` を設定すると、RSS に `itunes:owner` と `atom:link rel="self"` が入る
   - `prompt_persona`, `prompt_greeting` を新テーマ向けの語り口に合わせる
   - `tts_style` を新しい番組の話し方に合わせて書き換える（必須。空だと音声合成が失敗します）
   - 配信先URLが変わったら、既存の `docs/feed.xml` と `docs/index.html` は再生成される前提で扱う
3. **ニュースソースを入れ替える**
   - `config/sources.yml` の `keywords` を対象テーマ向けに変更
   - `rss_feeds` を収集したい媒体に入れ替える
4. **見た目を差し替える**
   - `docs/podcast_cover.jpg` を新しいカバー画像に差し替える
   - 推奨サイズは 1400x1400px、500KB 以下
5. **動作確認する**
   - `uv run python scripts/run_pipeline.py` を実行
   - 生成された `docs/feed.xml` と `docs/index.html` を確認
   - 問題なければ GitHub Pages と Podcast アプリで購読テスト

補足:
- `pyproject.toml` の `name` は Python プロジェクト名です。リポジトリ名と一致していなくても動作はしますが、配布名や環境表示も揃えたい場合は変更してください。
- `pyproject.toml` の `name` を変えた場合は `uv sync` または `uv lock` をやり直すのが安全です。

## 🔑 必要な Secrets

GitHub リポジトリの Settings → Secrets and variables → Actions に登録：

| 名前 | 必須 | 取得元 | 役割 |
|------|------|--------|------|
| `GEMINI_API_KEY` | ✅ | [Google AI Studio](https://aistudio.google.com/apikey) | 台本生成, 音声合成, Grounding Search |

`GITHUB_TOKEN` は Actions が自動で提供するため登録不要です。
### cron-job.org 用の Personal Access Token

外部 cron から `workflow_dispatch` を叩くため、GitHub の PAT を発行して cron-job.org に登録します（Actions の Secrets ではありません）。

- **Fine-grained token**: Repository access で `tasopen/newspicker` を選択 → Permissions → **Actions: Read and write**
- **Classic token**: scope で **`workflow`** にチェック

有効期限を設定し（例: 1 年）、期限切れ前に更新してください。

## ⚙️ セットアップ

1. このリポジトリを fork / clone
2. `config/podcast_meta.yml` の `base_url` を自分の GitHub Pages URL に変更
3. GitHub Secrets に `GEMINI_API_KEY` を設定
4. リポジトリの Settings → Pages → Source を `docs/` フォルダに設定
5. Actions タブから `daily_podcast.yml` を手動実行してテスト
6. （推奨）cron-job.org で毎朝 5:17 JST に起動するジョブを登録

### cron-job.org の設定

| 項目 | 値 |
|------|-----|
| URL | `https://api.github.com/repos/<owner>/<repo>/actions/workflows/daily_podcast.yml/dispatches` |
| Method | `POST` |
| Schedule | 毎日 05:17（Timezone: `Asia/Tokyo`） |
| Headers | `Authorization: Bearer <PAT>`<br>`Accept: application/vnd.github+json`<br>`Content-Type: application/json`<br>`User-Agent: cron-job.org` |
| Body | `{"ref":"master"}` |
| Timeout | 30 秒（API は即座に `204 No Content` を返す） |

成功時は `204 No Content` が返ります。ワークフローの完了は待たないため、30 秒で十分です。

curl で書くと以下のとおりです。

```bash
curl -X POST \
  -H "Accept: application/vnd.github+json" \
  -H "Authorization: Bearer $GITHUB_PAT" \
  -H "Content-Type: application/json" \
  -H "User-Agent: cron-job.org" \
  -d '{"ref":"master"}' \
  -m 30 \
  https://api.github.com/repos/<owner>/<repo>/actions/workflows/daily_podcast.yml/dispatches
```

## 💾 音声アーカイブ（Pages 容量対策）

GitHub Pages には **公開サイト 1 GB** の上限があります。音声を `docs/episodes/` に置き続けると必ず超過するため、`scripts/archive_episode.py` で MP3 の実体を **GitHub Releases**（`episodes-YYYY-MM` タグ、無料・容量無制限）へ退避します。

```yaml
archive:
  github_releases: true   # 既定 true
  # srt_retention_days: 6 # 省略時は dedupe_days を使う
dedupe_days: 6            # 重複回避で参照する過去エピソードの日数
```

`feed.xml` の `<enclosure>` と `<link>` は退避先 URL に書き換わりますが、**`<guid>` は変更しません**。購読者は同じエピソードのまま新 URL から取得できます。

```bash
# 最新エピソードのみ退避（日次ワークフローが自動実行）
uv run python scripts/archive_episode.py --latest --delete-local --allow-partial

# 既存分を一括移行（Actions の migrate_episodes.yml から実行）
uv run python scripts/archive_episode.py --all --delete-local --allow-partial

# 対象の確認だけ
uv run python scripts/archive_episode.py --all --dry-run
```

### SRT の保持と重複回避（`dedupe_days`）

`agents/editor.py` は過去の放送内容（SRT）をプロンプトに含めて「同じ話題を繰り返さない」ようにしています。SRT をすべて Releases へ退避すると editor が参照できなくなり、同じニュースを繰り返すため、**直近 `dedupe_days` 日分の SRT は `docs/episodes` に残します**。

| ファイル | docs に残すか | 理由 |
|----------|---------------|------|
| `*.mp3` | 退避後に削除 | 容量が大きい（Pages 1 GB 対策の本体） |
| `*.srt`（直近 `dedupe_days` 日） | **残す** | editor の重複回避で参照する |
| `*.srt`（それより古い） | 削除 | Releases に実体があり、editor も読まない |

SRT は 1 本 4〜8 KB 程度なので、6 日分でも 50 KB 未満です。古い SRT は**Releases に実体があると確認できたものだけ**削除します（未退避のまま消して enclosure を壊さないため）。

`dedupe_days` を変更したら、それに合わせて古い SRT を戻すか削除できます。

```bash
# Releases から直近 SRT を取り戻す（冪等・日次ワークフローでも自動実行）
uv run python scripts/backfill_srts.py
uv run python scripts/backfill_srts.py --dry-run   # 何を取り戻すか確認
uv run python scripts/backfill_srts.py --days 14   # 日数を一時的に広げる
```

### `--allow-partial` について

`--allow-partial` を付けると、**一部が失敗しても続行し、URL が確定したファイルだけ削除**します。未退避の実体は Pages 配信を継続するため、enclosure が壊れません。

付けない場合、1 ファイルでも失敗すると終了コード 1 になり、削除もコミットも行われません（過去にこれが原因で Pages が 1.24 GB まで肥大し、デプロイがタイムアウトしました）。

### 一括移行ワークフロー（`migrate_episodes.yml`）

Actions から手動実行します。入力パラメータは以下のとおりです。

| 入力 | 既定 | 説明 |
|------|------|------|
| `dry_run` | `true` | アップロードせず対象だけ表示 |
| `delete_local` | `false` | 退避後に `docs/episodes` の MP3 を削除 |

コミットステップは `always()` で実行されるため、部分成功でも `feed.xml` の書き換えと実体削除が反映されます。

> **注意**: 過去の MP3 を `git rm` しても `.git` のサイズは減りません。履歴から完全に消すには `git filter-repo` が必要です。

## 🛠 フィード自動メンテナンス

`scripts/maintain_feeds.py` は以下の機能を提供します：
- **生存確認**: 応答がないフィードを検知（3回連続で自動削除）
- **自動修復**: URL が変わった場合、Gemini Grounding Search で新しいアドレスを検索・更新
- **自動発見**: 人気の RSS フィードを Grounding Search で定期的に検索し、リストに追加

## ✍️ エディタープロンプトの使い方

台本生成は、[config/podcast_meta.yml](config/podcast_meta.yml) の `editor_prompt_template` で定義したプロンプトをもとに行います。`agents/editor.py` では、このテンプレートが見つからない場合に備えてフォールバック用の既定プロンプトを持っています。

- 主要な調整ポイントは `prompt_persona`、`prompt_greeting`、`tts_model`、`tts_style`、`short_title` などです。
- 文章のトーン、見出しの長さ、ふりがなルール、記事の並び順などは、このテンプレート内で制御できます。
- 新しいテーマに切り替えるときは、まず `editor_prompt_template` を編集して、読み上げ方針や用語ルールを合わせるのがおすすめです。
- ふりがなについては、括弧は読みのためだけに使い、括弧内はひらがな・カタカナの単純な読みのみとするルールを明示すると、音声化時のノイズを減らせます。

## 📢 臨時メッセージ（お知らせ）

[config/announcements.yml](config/announcements.yml) に放送日を指定して文言を登録すると、その日のエピソードだけ Greeting の直後に読み上げられます。

```
Greeting → 臨時メッセージ → ニュースのヘッドライン → 本文
```

```yaml
announcements:
  - date: 2026-11-21
    text: "ごめんなさい。昨日11月20日、間違えて2回配信してしまいました。配信の仕組みを直したので、今日以降は大丈夫なはずです。それでは、本日のニュース。"
    enabled: true
```

- `date` は日本時間の `YYYY-MM-DD`。**その日のみ**有効です。
- `enabled: false` で一時停止できます（省略時は `true`）。
- 過去日付のエントリは自動的に無視されるため、削除し忘れても実害はありません。
- 同日に複数件ある場合は、上から順に連結して読み上げます。
- 文言は LLM を通さず一字一句そのまま音声化されます。TTS に直接渡るため、括弧はふりがな以外に使わず、英語・略語・記号を避けて句点で終えてください。
- この文言は音声と SRT にのみ含まれ、フィードの `description` は汚しません。

実装は [agents/announcements.py](agents/announcements.py) にあり、`scripts/run_pipeline.py` が読み上げ用の `full_script` にだけ適用します（`update_feed` へは元の headline を渡すため、フィードの説明文は変わりません）。Greeting は `config/podcast_meta.yml` の `prompt_greeting` から `agents/editor.py` と同じ規則で再構成して先頭一致を判定します。

```bash
# 臨時メッセージのテストのみ実行
uv run python -m unittest tests.test_announcements -v
```

## 🎙 TTS の設定（`tts_style` / ふりがな / ログ）

音声合成の挙動は `config/podcast_meta.yml` の以下のキーで制御します。

| キー | 既定 | 説明 |
|------|------|------|
| `tts_style` | （必須） | 話し方・ペルソナの指示。台本本文とは別に `speech_metadata.style` として API に渡します。空だと `ValueError` で失敗します。 |
| `furigana_conversion` | `true` | `true` のとき、音声合成前に「名称（よみ）」を読みへ置き換えます。`false` なら括弧付きの原文をそのまま渡します。 |
| `log_tts_input` | `false` | `true` のとき、TTS に送信した style と台本全文を `----- TTS PROMPT BEGIN/END -----` で囲んでログ出力します（ログ量が増えるため通常は `false` 推奨）。 |

- 台本本文は `text` にそのまま渡し、ペルソナ指示は `speech_metadata.style` に分離しています（`agents/voice.py` の `_build_tts_contents`）。
- チャンク間は前後の無音を落として 0.4 秒の間を挿入する（`agents/voice_concat.py`）。
- `--debug` を付けると、実際に送信する style と台本を `<mp3>.tts_prompt.txt` に保存します。

### TTS 音声品質ガード（`tts_duration_guard`）

Gemini TTS が台本を省略・要約したり、余計なフレーズを追加したりするハルシネーションを、追加 API なしで検出する簡易ガードです。TTS に送信した文字数と生成 WAV の再生時間から読み上げ速度（cps）を算出し、想定範囲を外れたチャンクだけを再生成します。

```yaml
tts_duration_guard:
  enabled: true
  expected_chars_per_second: 6.0   # 標準読み上げ速度
  max_speed_multiplier: 1.3        # 上限倍率（速すぎる＝短すぎる）
  min_speed_multiplier: 1.3        # 下限倍率（遅すぎる＝長すぎる）
  min_chars: 80                    # これ未満の短いチャンクは判定対象外
  max_regenerations: 2             # 異常時の追加生成回数（初回含め最大3回）
```

- 判定は `cps > expected × max_speed_multiplier`（既定 7.8）または `cps < expected / min_speed_multiplier`（既定 4.62）で `ABNORMAL`。
- 異常な WAV は破棄し、同じ台本・同じ設定でそのチャンクだけ再生成します。再生成後も異常なら例外でエピソード生成を失敗させ、不完全な音声を公開しません。
- 文字数は `_prepare_tts_script()` 後の TTS 送信テキスト（空白除く）を基準にします。
- ログは `[voice][guard] segment=1 chars=277 duration=84860ms cps=3.26 status=OK` 形式。
- `scripts/run_pipeline.py` と `scripts/regenerate_episode.py` の両方に適用されます。
- 検出できないケース: 台本と同程度の長さで別内容を読む、一部単語の誤読、ふりがなの二重読みなど（時間ベースの簡易ガードの限界）。

## 🔁 既存エピソードの再生成

公開済みエピソードの音声だけを作り直したい場合は `scripts/regenerate_episode.py` を使います。SRT からテキストを読み、TTS で再合成して MP3 と SRT を上書きし、`feed.xml` の `enclosure length` と `itunes:duration` を更新します（`guid` / `pubDate` / ファイル名は変えないため、購読者には同一エピソードとして届きます）。

```bash
# SRT を指定して再生成（announcements.yml の当日分も先頭に挿入される）
uv run python scripts/regenerate_episode.py docs/episodes/2026-12-18_051746.srt

# オプション
#   --no-announcements   臨時メッセージを挿入しない
#   --date YYYY-MM-DD    使用する announcements の日付を明示（既定は SRT ファイル名の日付）
#   --debug              PCM や送信プロンプトを保存
```

- 言語チェック（Gemini）で日本語以外と判定されたセグメントは最大 3 回まで再試行します。
- TTS 音声品質ガード（`tts_duration_guard`）も適用され、読み上げ速度が異常なセグメントは再生成されます。
- 再生成後は MP3/SRT を Releases の該当アセットへ `gh release upload episodes-YYYY-MM <files> --clobber` で差し替え、`feed.xml` をコミットして Pages ビルドを確認します。
- ローカルで実行する場合は `uv run python ...`（または `.venv\Scripts\python.exe`）を使ってください。素の `python` は依存パッケージの無いシステム Python に解決されることがあります。

## ✅ テスト

```bash
uv run python -m unittest tests.test_announcements tests.test_voice tests.test_scout tests.test_voice_concat tests.test_pipeline_voice_guard -v
```

`tests/` には `__init__.py` が無いため、`unittest discover -s tests` ではなくモジュール名を直接指定して実行します。

## 📱 アプリでの購読

Podcast アプリ（AntennaPod, Apple Podcasts 等）を開き、以下の URL を登録：
```
https://<あなたのユーザー名>.github.io/<あなたのリポジトリ名>/feed.xml
```

## 📦 依存関係・環境構築

[uv](https://docs.astral.sh/uv/) を使用します。

```bash
# 依存パッケージのインストール
uv sync

# パイプラインの手動実行
uv run python scripts/run_pipeline.py

# フィードメンテナンスの手動実行
uv run python scripts/maintain_feeds.py --auto-add
```

### ⚠️ google-genai 3.x と API バージョン（`v1beta` 必須）

google-genai **3.0.0** で破壊的変更があり、Gemini Developer API の既定バージョンが `v1beta` → **`v1`** になりました（Vertex AI / Enterprise は `v1beta1` のまま影響なし）。

`v1` では以下が利用できません。

- TTS モデル（`gemini-3.8-flash-lite-tts` など）と `speech_config`
- `gemini-flash-latest` / `gemini-pro-latest` などの `-latest` エイリアス、一部の `-preview` モデル
- Live API、コンテキストキャッシュ（`caches`）

そのため `agents/voice.py` では `HttpOptions` に `api_version="v1beta"` を明示しています。これを外すと次のエラーになります。

```
400 INVALID_ARGUMENT: Unknown name "speechConfig" at 'generation_config'
```

コードで指定する代わりに、環境変数 `GOOGLE_GENAI_API_VERSION=v1beta` でも復帰できます（`HttpOptions` の指定が優先）。ただし意図がコードに残らないため、本リポジトリではコード側で明示しています。

> 3.0.0 では既定の HTTP クライアントも `httpx` → `httpx2` に変わり、`httpx` は既定でインストールされなくなりました。`httpx` を直接使うコードを追加する場合は `google-genai[httpx]` を入れてください。

## 🛠 開発とデバッグ

### デバッグモードの利用
パイプライン実行時に `--debug` フラグを付けることで、デバッグ情報が出力され、中間データが保存されます。

```bash
uv run python scripts/run_pipeline.py --debug
```

- **PCMデータの保存**: `docs/episodes/` 内に、TTSから返された生の音声データ (`.pcm`) が保存されます。音声品質の確認に利用できます。
- **詳細なエラーログ**: APIレスポンスの詳細（finish_reason や安全しきい値の状態など）が出力されます。

### 最近の改善点
- **TTS ペルソナを `speech_metadata.style` へ移行**: 台本本文にペルソナ指示を混ぜる方式をやめ、`config/podcast_meta.yml` の `tts_style` を `speech_metadata.style` として渡す方式に変更（`agents/voice.py` の `_build_tts_contents`）。指示文の読み上げ漏れを防ぎます。
- **ふりがな変換の ON/OFF**: `furigana_conversion` で音声合成前の「名称（よみ）」置換を切り替え可能に（newspicker は `false` 運用）。
- **TTS プロンプトのログ出力**: `log_tts_input: true` で送信した style と台本全文をログに残せるように（既定 `false`）。
- **TTS 音声品質ガード**: `tts_duration_guard` で TTS 入力文字数と再生時間から読み上げ速度を判定し、短すぎる／長すぎるハルシネーションを検出して該当チャンクのみ再生成（`agents/voice.py` / `scripts/run_pipeline.py` / `scripts/regenerate_episode.py`）。
- **RSS 取得のタイムアウト**: `agents/scout.py` が `requests.get(timeout=...)` でフィードを取得するようになり、応答しないホストでパイプライン全体が止まる問題を解消。タイムアウトは `config/sources.yml` の `selection.request_timeout_sec`（既定 15 秒）で変更可能。フィードごとに `[scout] fetching/ok/FAIL` を出力します。
- **深夜到着の schedule をガード**: `schedule` が 05:30 JST より前に届いた場合は前日分の遅延到着とみなして skip し、主系の `workflow_dispatch` に任せます。
- **Pages ビルドの自動確認**: 日次ワークフローの最後で Pages ビルドの状態を確認し、失敗・stuck の場合は再ビルドを要求します。
- **既存エピソードの再生成**: `scripts/regenerate_episode.py` が `--date` / `--no-announcements` / `--debug` に対応し、`announcements.yml` の当日分を先頭に挿入して再生成できるように。
- **google-genai 3.x 対応**: SDK の既定 API バージョンが `v1` になり TTS が `400 Unknown name "speechConfig"` で失敗していたため、`agents/voice.py` で `api_version="v1beta"` を明示。
- **スケジュール遅延対策**: GitHub の `schedule` は毎時 0 分に大幅に遅延するため、cron-job.org からの `workflow_dispatch`（05:17 JST）を主系に、GitHub cron を `47 20 * * *`（05:47 JST）の保険として併用。`concurrency` と同日チェックで二重生成を防止。
- **Pages 容量対策の完成**: `--allow-partial` により部分成功でも削除・コミットを続行。MP3 は GitHub Releases へ退避し、直近 `dedupe_days` 日分の SRT は重複回避のため `docs/episodes` に残す。
- **重複放送の修正**: SRT を全て退避したことで editor が過去放送を参照できず同じニュースを繰り返していた。`dedupe_days`（既定 6）日分の SRT を残し、`scripts/backfill_srts.py` で Releases から復元するように修正。アーカイブ先は GitHub Releases のみ（archive.org 連携は削除）。
- **パイプライン安定化 (3段階防御)**:
  - **実行時間ログ**: 全セクション（@scout, @editor, @voice, @android）とVoice各segmentの実行時間を `[timing]` / `[voice]` ログで出力。どこで時間を消費しているか特定可能。
  - **GitHub Actions タイムアウト**: `Run pipeline` ステップに `timeout-minutes: 60` を設定。長時間のハングを防止。
  - **API タイムアウト・リトライ**: Gemini API 呼び出しに120秒のタイムアウトと最大3回のリトライ（指数バックオフ+jitter）を実装。一時的なAPI障害を自動回復。恒久的エラー（400系）は即時失敗。
- エディタープロンプトでは、括弧はふりがな表示にのみ使用し、括弧内はひらがな・カタカナの単純な読みだけにするルールを明示しました。
- 音声合成前のテキスト整形では、1文に複数の括弧付き表記があっても、前後の文脈を巻き込まずに各ふりがなを処理するようにしました。

### 便利な環境変数
ローカルでの開発・テスト時に以下の環境変数を設定することで、動作をカスタマイズできます。

- `GEMINI_API_KEY`: 必須。
- `TEST_OUTPUT_PATH`: 出力先（通常は `docs/`）を一時的に別の場所に変更したい場合に使用します。

> ffmpeg が必要です。GitHub Actions には標準搭載されています。
