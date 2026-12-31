---
name: testlink-worktime
description: Use for listing your own TestLink working hours (Other Tasks Submit, 工時), or for recording or correcting one entry after the user confirms the preview.
---

# TestLink 工時（Other Tasks）

使用 `testlink-mcp` 的 `worktime` toolset。欄位與錯誤碼的細節見 `docs/testlink-mcp-v2.md` 的 Working Hours and Release Note Lists。

查詢用 `testlink_list_other_tasks`：`start_date` 與 `end_date` 一起給，或都不給（最近 7 天）。

新增或修正用 `testlink_submit_other_task`，每次一筆：

1. 日期、`task_type`、工時（小時）、project、plan、標題都由使用者提供或確認；缺少就問，不可自行猜測或補滿工時。`task_type` 為 3、4 時標題填 case ID；Off 不填 project、plan、標題。
2. 產生 preview，向使用者列出：要寫入的內容、當天已有的紀錄、寫入前後總工時、可能重複的項目、`side_effects`（TestLink 可能和網頁一樣寄出通知信）與警告。
3. 使用者明確確認後，以相同輸入、未變更的 `preview_digest`、`write=true` 寫入一次。多筆就逐筆預覽，可一次列給使用者確認，再逐筆寫入。
4. 結果須為 `verified`。回 `OTHER_TASK_INDETERMINATE` 或 `OTHER_TASK_READBACK_MISMATCH` 時不可重送，先用 `testlink_list_other_tasks` 查當天紀錄並回報使用者。

修正既有紀錄帶 `task_id` 與該筆目前的日期，只能改工時、標題、說明、`rm_id`。API 不能刪除紀錄；改日期、類型、plan，或已連動 Redmine 的紀錄，請使用者到網頁操作。

不更新 Redmine，也不替他人登記。回 `CONFIG_MISSING` 時請使用者自行補設定，不要讀取或修改 env 檔，也不要改用瀏覽器送表單。
