# fuwamu-chat-archive

宵夢ふわむ Ch. のアーカイブ配信チャットから、リスナー一人ひとりの「一番古いコメント」を集計し、公開ページ（GitHub Pages / `docs/index.html`）として公開するリポジトリです。

## 仕組み

- `data/` — 集計済みデータ（投稿者ごとの最古コメント、絵文字・スタンプ画像キャッシュなど）
- `scripts/update_data.py` — チャンネルの配信一覧を確認し、**まだ処理していない新しい配信だけ**チャットを取得して `data/aggregate.json` に反映する
- `scripts/build_site.py` — `data/aggregate.json` と `template.html` から `docs/index.html` を再生成する
- `.github/workflows/update.yml` — GitHub Actions で毎日 JST 0:00 に上記2つを自動実行し、変更があればコミット・push する

## GitHub Pages の有効化（初回のみ・手動）

1. リポジトリの Settings → Pages
2. Source を `Deploy from a branch` にし、Branch を `main` / フォルダを `/docs` に設定して Save

数分後に `https://kesunke.github.io/fuwamu-chat-archive/` で公開されます。以降は Actions が `docs/index.html` を更新するたびに自動反映されます。

## メンバー限定配信について（任意設定）

新しい配信がメンバー限定の場合、通常のチャット取得では失敗し `data/pending_member.json` に保留されます。認証して取得したい場合は、リポジトリの Settings → Secrets and variables → Actions で `YT_COOKIES` という名前のシークレットを作成し、ブラウザ拡張機能（例: "Get cookies.txt LOCALLY"）でエクスポートした `cookies.txt` の中身をそのまま貼り付けてください。

Cookieは時間が経つと無効化されるため、メンバー限定の新配信が出るたびに失敗する場合は再エクスポートしてシークレットを更新してください（失敗しても他の配信の処理やサイト更新は止まりません。該当配信は `pending_member.json` に残り続け、次回以降有効なCookieがあれば自動的にリトライされます）。

## 手動実行

Actions タブ → `Update chat archive` → `Run workflow` でいつでも手動実行できます。
