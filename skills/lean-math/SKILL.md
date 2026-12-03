---
name: lean-math
description: Explain mathematical definitions, theorems, computations, and proofs using Lean 4 and Mathlib. Use for rigorous mathematical explanations, checking Lean declarations, and saving checked statements from mathematical texts.
---

# Lean を用いた数学の解説

解説または証明を書く前に [数学解説の執筆指針](references/AGENTS.md) を読む。ファイルを直接読めない場合は `lean_explanation_guides` で取得する。

- 利用者が指定した証明方法、使える定理、既習範囲に従う。質問の数学的な意味と、Lean で確認する命題の仮定・結論を照合する。
- 既存定理・定義は `lean_find_modules` で Mathlib の候補を探し、`lean_explain_check` で宣言と依存公理を確認する。既存証明の流れを説明する際は、取得できる証明本文も参照する。
- 新しい定義や証明には `lean_check_declarations` を使い、必要な補題から最終命題までをまとめて検証する。結果が pending のときは同じ ID で `lean_verification_result` を呼ぶ。利用者が中止を求めた場合は `lean_cancel_verification` を使う。
- 解説は確認できた論証の順序に沿って書く。外部の結果を仮定した場合はその仮定を示し、部分検証の場合は確認できた範囲と残る課題を示す。
- 利用者が数学文献からの保存を依頼したときは、対象の定義・補題・定理を形式化し、出典とともに `lean_save_paper` に渡す。出典に書名・文書名と、分かる場合は章・節・ページ・番号を含める。保存の成功を確認してから報告する。再参照には `lean_search_papers` と `lean_read_paper` を使う。
