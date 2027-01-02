# SF6 リプレイ解析の作業ガイド

## 依頼の種類を確認する

- **試合の解析**　このフォルダの [sf6-replay-review](skills/sf6-replay-review/SKILL.md) に従う。展開したZIPでも、ここをプロジェクトのルートとして扱う。別の場所に登録した同名のスキルを呼び出したときも、このプロジェクトの同梱手順と [技振り・間合い](docs/moves.md) を使う。指定された録画だけを扱い、準備や動作確認のために動画を送信しない。解析ではブランチ操作やコミットは不要。
- **アプリの開発**　[仕様と検証手順](requirements.md) を読み、変更箇所に関係するテストを確認する。起動方法や操作を変えたら [README](README.md) を、解析の流れや検査を変えたら [仕組み](docs/how_it_works.md) と同梱スキルも見直す。

## ブランチと公開範囲

- 対象は `kimumu/SF6_analysis_combo`。着手前に `git status -sb` と `git remote -v` で作業場所と差分を確認する。既存の作業を消したり、無関係な差分を混ぜたりしない。
- `main` は配布できる安定版として保つ。通常の開発は `develop` で進める。独立した機能は必要に応じて `develop` から `feature/<内容>` を作り、テスト後に `develop` に戻す。
- **GitHubにプッシュしたブランチはすべて公開される。** 録画、切り出し画像、個人の解析結果・下書き、ログ、認証情報、個人の絶対パスは含めない。動作例には架空のデータを使う。
- コミット前に `git var GIT_AUTHOR_IDENT` と `git var GIT_COMMITTER_IDENT` のメールが GitHub の `@users.noreply.github.com` であることを確認する。対象ファイルだけをステージし、`git diff --cached --check` と `git diff --cached` で内容を確認する。
- プッシュは依頼の範囲で対象のブランチやタグだけを指定する。ローカルの退避履歴 `refs/archive/` は公開しない。`git push --mirror` は使わない。

## 動作確認

プロジェクト直下の PowerShell で実行する。録画の送信やゲーム・OBSの起動は不要。

```powershell
uv sync --locked
.\.venv\Scripts\python.exe -m pytest -q
$tests = (Get-ChildItem tests -Filter '*.test.mjs').FullName
node --experimental-default-type=module --test $tests
```

- 起動確認には `.\.venv\Scripts\python.exe -m sf6_analysis app --no-browser` を使う。表示されたURLで画面と試合一覧を確認し、終了する。
- 保存形式の変更時は、過去の試合の読み込みと保留中の解析の再開も検証する。利用者の `analysis/app_runs/` をテストに使わない。

## 安定版を公開するとき

1. 公開を依頼されたら、対象の変更とバージョンを確認する。`pyproject.toml` と `uv.lock` のアプリのバージョンを揃え、テスト済みの変更を `main` に反映する。
2. `main` の対象コミットに `vX.Y.Z` 形式の新しいタグを付ける。公開済みタグの付け替えはしない。
3. 作業フォルダの外に、タグの追跡ファイルだけでZIPを作る。次の例では `$version` にタグの数字部分を設定する。

   ```powershell
   $version = '0.1.0'
   $out = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())
   New-Item -ItemType Directory -Path $out | Out-Null
   git archive --format=zip --prefix="SF6_analysis_combo-$version/" -o "$out\SF6_analysis_combo.zip" "v$version"
   ```

4. ZIPの中身を確認し、別フォルダに展開して [初回起動手順](README.md#1-アプリを起動する) を試す。既存の仮想環境や個人データに依存しないことを確認する。
5. GitHub Releases に変更点と起動方法を記載し、検証したZIPを **`SF6_analysis_combo.zip`** という固定名で添付する。安定版を最新版として公開し、ログインなしで [最新版のZIP](https://github.com/kimumu/SF6_analysis_combo/releases/latest/download/SF6_analysis_combo.zip) を取得してハッシュを照合する。
6. `develop` にリリース時の変更が含まれることを確認し、次の開発に戻る。
