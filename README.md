# Lean Math

Lean 4 と Mathlib を用いて数学の定義・定理・証明を検証し、自然言語で解説する Agent Plugins 1.0.0 パッケージです。「この定理を証明して」「この定義を例とともに解説して」のように質問できます。

- 既存定理の型と依存公理を確認します。
- 新しい定義・補題・証明をネットワークから隔離した Docker コンテナで検証します。
- 利用者の依頼に応じて、数学文献から形式化した宣言を検証し、出典とともに保存します。資料は検索・再参照できます。
- 解説には [数学解説の執筆指針](skills/lean-math/references/AGENTS.md) を使います。

## セットアップ

Python 3.13、Git、elan 経由の `lean` と `lake`、Linux コンテナを実行できる Docker が必要です。Docker の検証イメージは linux/amd64 を使用します。以下は Windows x64 用のコマンド例です。クライアントが `python` を解決する環境で実行してください。

```powershell
python -m pip install -r requirements.txt
python setup_lean.py --data-dir "C:/path/to/client/plugin-data/lean-math"
```

`--data-dir` にはクライアントがこのプラグインに割り当てる `PLUGIN_DATA` の実際のパスを指定します。省略時はユーザーのホームディレクトリにある `.lean-math` です。セットアップはそこに固定版の Lake プロジェクトを配置し、Mathlib のビルドキャッシュを取得して、Docker イメージをビルドします。初回はネットワーク接続と空き容量が必要です。

対応クライアントの手順で、このフォルダーをプラグインとして読み込みます。MCP は `mcp.json` に従って stdio で起動します。手動で MCP を起動する場合は、セットアップに用いたデータディレクトリを環境変数 `PLUGIN_DATA` に設定し、`python MathServer.py` をクライアントの stdio コマンドに指定します。

保存済みの数学文献はデータディレクトリの `sources/` に書き込みます。文献保存ツールの `paper_id` などの名前は既存実装との互換性のために維持しています。

## 初期動作確認

セットアップ後、同じデータディレクトリを指定して実行します。

```powershell
python check_lean.py --data-dir "C:/path/to/client/plugin-data/lean-math"
```

stdio でサーバーを起動し、Docker 内の Lean で Mathlib のモジュールを読み込み、短い証明を確認します。成功すると `OK` と表示されます。確認用の宣言は資料として保存されません。このコマンドで確認するのは MCP 接続、Mathlib の読み込み、Docker の検証経路です。

## ライセンス

このパッケージのプラグイン、設定、文書には [CC0 1.0 Universal](LICENSE) を適用します。

Lean、Mathlib、Python パッケージなどの外部依存はセットアップ時に取得され、それぞれのライセンスが適用されます。

