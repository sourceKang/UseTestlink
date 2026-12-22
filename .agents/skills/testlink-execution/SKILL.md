---
name: testlink-execution
description: Use for exact TestLink target discovery, checking latest results, creating a build, previewing or appending protected execution results, or linking a Redmine bug to a testcase. Not for editing testcases or importing a whole report.
---

# TestLink Execution

使用 `testlink-mcp` 的 `execution` toolset，涉及寫入時讀 `docs/quickref-workflow.md`；只有其末段列出的情況才讀完整的 `docs/workflow.md`。

1. 以 `testlink_resolve_execution_target` 一次解析明確 project、plan、platform、build 與 testcase external ID；零筆或多筆都停止，不猜測最接近名稱。
2. 用 `testlink_report_execution` 產生 preview，檢查 target、status、notes、Redmine trace、operation ID 與 digest。
3. 使用者確認後，以完全相同輸入、digest、`write=true` append execution。
4. 要求 readback／audit 證據；若驗證不明，不可宣稱成功或重複寫入。

若 notes 連到 Redmine，必須含 issue ID/URL、reuse 狀態與 dedupe key。overwrite／delete 必須另行明確確認，不屬一般流程。

確認多筆最新結果時用 `testlink_get_latest_results`（同一個精確 build/platform，搭配 `expected_status` 只列出不符合者），不要逐筆呼叫 `get_last_result`。

建 build 用 `testlink_create_build`：先以精確 project、plan、build 名稱預覽，`duplicate_found` 為 true 就停止；使用者確認後以相同輸入與 digest 寫入，結果須為 `verified`。回 `BUILD_WRITE_INDETERMINATE` 時不可重試，請使用者到 TestLink 頁面確認。

## 關聯 Redmine bug（`testlink_link_bug`）

呼叫此工具前（含預覽）先完整閱讀 `references/link-bug.md` 並照其步驟操作。不可省略的底線：

- 每次寫入一定會新增一筆 execution，且同一 build 第一次關聯會在 Redmine 自動留言；預覽時要告知使用者，明確確認後只寫入一次。
- 結果只能說「已送出關聯請求」，不可宣稱關聯成功。
- 回 `LINK_BUG_INDETERMINATE` 時不可重試；回 `CONFIG_MISSING` 時請使用者自行補設定，不要讀取或修改 env 檔。

此工具不關單、不改 Redmine 狀態、assignee 或版本。細節見 `docs/testlink-mcp-v2.md` 的 Protected Bug Linking。

## 沒有 API 的自訂 TestLink 頁面

只能讀表單頁本身（欄位名稱、選項）。表單的送出或處理端點一律不送任何 HTTP 請求，包括 HEAD、GET 與不帶 cookie 的探測：PHP 收到 HEAD 也會執行整支程式。要自動化先請管理員開放正式 API 或書面同意。
