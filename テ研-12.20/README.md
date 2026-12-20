# 図書館貸出システム(Googleログイン / Render デプロイ版)

## A. Google側の設定(先に実施)
1. Google Cloud Console でプロジェクトを作成
2. 「APIとサービス」→「OAuth同意画面」を設定(テスト中は「テストユーザー」に自分のGmailを追加)
3. 「認証情報」→「OAuthクライアントID」→ 種類「ウェブアプリケーション」
4. 「承認済みのリダイレクトURI」に追加
   - ローカル: `http://localhost:5000/auth/callback`
   - 本番:     `https://<あなたのサービス名>.onrender.com/auth/callback`(デプロイ後にURLが決まる)
5. クライアントID / シークレットを控える

## B. Render へのデプロイ
1. このフォルダの中身を GitHub リポジトリのルートに push
   (`app.py` `templates/` `requirements.txt` `render.yaml` がルートに来るようにする)
2. Render ダッシュボード → New → **Blueprint** → リポジトリを選択
   → Web サービスと PostgreSQL が自動で作られる
3. 入力を求められる環境変数を設定
   - `GOOGLE_CLIENT_ID`
   - `GOOGLE_CLIENT_SECRET`
   - `LIBRARIAN_EMAILS`(司書にするGmail。カンマ区切りで複数可)
4. デプロイ完了後、発行された `https://xxxx.onrender.com` を
   手順A-4 のリダイレクトURIに登録
5. URLを開き「Googleでログイン」

`SEED_SAMPLE_DATA=1` の間は、初回起動時にサンプル蔵書が入ります。
本番運用に入ったら 0 に変更するか、環境変数を削除してください。

### Render を使わない場合
`Procfile` 付きなので Heroku / Railway / Fly.io 等でも動きます。
必要な環境変数は `SECRET_KEY` `DATABASE_URL` `GOOGLE_CLIENT_ID`
`GOOGLE_CLIENT_SECRET` `LIBRARIAN_EMAILS` と、本番を示す `PRODUCTION=1`(Render では自動判定)。

## C. ローカル実行
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export GOOGLE_CLIENT_ID=... GOOGLE_CLIENT_SECRET=... LIBRARIAN_EMAILS=あなたのGmail SEED_SAMPLE_DATA=1
python app.py     # http://localhost:5000
```
`DATABASE_URL` 未設定ならSQLiteを使います。

## 任意の環境変数
- `ALLOWED_EMAIL_DOMAIN` … 例 `example.ac.jp` を設定すると、そのドメインのGoogleアカウントだけ許可

## 注意
- Render の無料プランはアクセスがないとスリープし、復帰に時間がかかります。無料のPostgreSQLには期限・容量の制限があるため、最新の条件を Render の料金ページで確認してください。
- SQLite のままクラウドに置くとデプロイや再起動でデータが消えることがあるため、本番は必ずPostgreSQLを使ってください。
- 「OAuth同意画面」が「テスト」のままだと、登録したテストユーザー以外はログインできません。一般公開する場合は公開ステータスへの変更が必要です。
