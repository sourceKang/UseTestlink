# TestLink Agent 架構

## 目標架構（v2）

```mermaid
flowchart LR
    R["Automation Report"] --> Q["qa-integration-agent"]
    Q --> C["qa-mcp-contracts v1/v2"]
    Q --> T["testlink-mcp"]
    Q --> M["redmine-mcp"]
    T --> TL["TestLink"]
    M --> RM["Corporate Redmine / eITS"]
    Q --> A["Workflow audit"]
    T --> AT["TestLink operation audit"]
    M --> AR["Redmine operation audit"]
```

| 元件 | 唯一責任 | 可持有的認證 |
|---|---|---|
| `testlink-mcp` | TestLink discovery、精確 target resolution、testcase/execution preview/write、readback verification、operation idempotency | TestLink only |
| `redmine-mcp` | Redmine metadata/template、dedupe、issue/comment preview/write、image upload、operation idempotency | Redmine only |
| `qa-integration-agent` | report parsing、跨系統規劃、persisted preview artifact、compact summary、traceability、workflow audit/resume | 不持有上游 API key |
| `qa-mcp-contracts` | 版本化 schema、canonical payload、digest 與安全驗證 | 無 |

這是「分開 MCP、集中協調」，不是拆成互不相干的兩個 Agent。不同維護團隊可以獨立發版與處理認證；跨系統規則仍由 coordinator 保持一致。舊 `testlink-agent-mcp` 是相容層，僅用於 shadow 與回退，不新增正式整合能力。

## 信任與失敗邊界

- TestLink 與 Redmine 憑證不得交叉放入另一個 MCP，也不得出現在 coordinator tool arguments。
- coordinator 只持有 `QA_TESTLINK_MCP_ENV_FILE`／`QA_REDMINE_MCP_ENV_FILE` 路徑，透過隔離的 stdio child process 呼叫 ownership-specific MCP；child environment 會移除另一系統與 parent 中的 credential variables。
- 一次 preview、execute 或 resume 批次中，coordinator 對每個 ownership-specific MCP 只啟動一個 stdio child（`StdioMcpPorts.session()`）；逐筆 testcase 仍各自以 `tools/call` 送出，保有自己的 child operation id、preview digest 與 operation audit。批次結束即關閉 child；逾時或異常退出的 child 不再重用。
- child 會繼承 client 的工作目錄（Claude Desktop 為 `C:\Windows\System32`，不可寫）。因此三層 audit 的位置由 coordinator 決定：以 execute 的 `audit_dir`（resume 時為被接續的 workflow audit 所在目錄）為絕對根目錄，child audit 分別寫入 `<audit_dir>/testlink`、`<audit_dir>/redmine`，並在每次 child write 時以 `audit_dir` 明確傳入。目錄在任何外部寫入前建立；失敗即回報 `AUDIT_DIR_NOT_WRITABLE` 與絕對路徑。
- 只有 coordinator 啟動的 TestLink batch child 會帶 `TESTLINK_MCP_BATCH_SESSION=1`：該 child 在自身行程內只做一次 `checkDevKey` 與 project/plan/platform/build 名稱解析並重用。認證與解析仍留在 `testlink-mcp`，coordinator 不取得 credential，也不自行傳入 TestLink ID。使用者長駐的 `testlink-mcp` 不設定此變數，每次呼叫照常重新解析。execute 批次會重新解析一次，並逐筆與 preview 時的 target digest 比對。
- 三個服務各自 health check、audit 與 release；單一服務故障不得造成另一系統重複寫入。
- coordinator 只交換 contracts 定義的資料，不依賴自然語言 handoff。
- 每筆操作以 `operation_id`、`correlation_id`、payload digest 與 dedupe key 串起三層 audit。
- `corp`／`sandbox` 必須在每個寫入邊界重新驗證，不能只相信呼叫端。

## 相容與演進

- `testlink-mcp` console entrypoint 指向純 TestLink v2 adapter。
- `redmine-mcp` 是獨立 Redmine/eITS adapter。
- `qa-integration-agent-mcp` 是跨系統唯一推薦入口。
- `testlink-agent-mcp` 與舊 CLI 保留一個主要版本作為相容／rollback 路徑。
- contracts 以 major version 演進；v1 欄位語意凍結，破壞性變更建立 v2 而非靜默修改。多節點匯入（`reports: [{label, path}]`）的 plan、preview 與 workflow audit 使用 `contracts/v2`（`schema_version: "2.0"`），記錄每份 report 的 hash；單一 `report` 仍產生 v1 plan 與相同 digest。報表合併與 Redmine lead node 規則屬 coordinator 責任，`testlink-mcp`／`redmine-mcp` 仍只收到逐筆 testcase 的 v1 child contract。
- Artifact execute/resume 使用新增工具名稱；既有 v1 execute/resume 留在 `legacy`/`all` toolset，避免以 token 優化為由破壞已發布契約。

`testlink-agent` 提供 `testlink-mcp` server，讓 agent 能安全操作 TestLink，並受控地整合公司 Redmine/eITS 流程。

本專案是 QA 整合層。它不取代 TestLink，也不建立第二套正式 Redmine 流程。

## 系統角色

```text
Automation Report
        |
        v
testlink-agent / testlink-mcp
        |
        +--> TestLink
        |
        +--> Corporate Redmine / eITS
```

## 資料權責

| 領域 | Source of truth | 說明 |
|---|---|---|
| Test project、test plan、platform、build | TestLink | `testlink-agent` 透過 XML-RPC 讀寫。 |
| Test case 與 execution result | TestLink | Execution notes 可以包含 Redmine 追溯資訊。 |
| Bug、RM#、eITS#、assignment、status、fixed version | Corporate Redmine/eITS | 正式缺陷必須使用公司系統。 |
| Automation report 匯入決策 | `testlink-agent` preview + 使用者確認 | 寫入操作必須 opt-in。 |
| 操作證據 | 三個正式 MCP：`<data dir>/{qa_audit,testlink_audit,redmine_audit}`（`TESTLINK_AGENT_DATA_DIR`，Windows 預設 `%LOCALAPPDATA%\testlink-agent`，其他系統 `~/.testlink-agent`），可用 `audit_dir` 指定 | 舊 CLI／`testlink-agent-mcp` 仍預設 `local/audit/`（由 git ignore）。 |

## 部署邊界

TestLink 與 Redmine/eITS 必須分開：

- 分開的 service
- 分開的 database
- 分開的 backup 與 restore 流程
- 分開的使用者角色與權限
- 只透過 API 整合

如果之後部署本機 Redmine，必須明確命名並文件化為 sandbox。它不能用於正式 RM#、eITS#、release note 或 PQA import 流程。

選用的 `infra/redmine-sandbox/` compose 設定只供開發使用。它不是 production Redmine recipe，也不能接到正式 TestLink/PQA release-note 流程。

## 環境 Profile

每一次可寫入操作都必須知道目標環境：

```text
TESTLINK_AGENT_PROFILE=corp
REDMINE_ENV=corp
```

或：

```text
TESTLINK_AGENT_PROFILE=sandbox
REDMINE_ENV=sandbox
```

`corp` 代表公司正式 TestLink 與公司 Redmine/eITS 流程。`sandbox` 代表本機或開發專用系統。agent 不可推論 sandbox Redmine 是正式系統。

## 寫入安全模型

所有寫入路徑都遵守這個模型：

```text
parse input
  -> validate schema and target profile
  -> resolve TestLink target
  -> compute dedupe key for Fail/Error results
  -> preview TestLink and Redmine actions
  -> wait for explicit confirmation
  -> write
  -> read back and verify
  -> record audit log
```

Testcase create/update 另有 row policy：預設將邏輯步驟合併成單一 TestLink row；
`single_step=false` 只有在同一份已審閱 preview 明確包含 `allow_multi_row=true`
時才可寫入。寫入後若 TestLink 讀回的 row 數或內容不同，操作必須記為
`verification_failed`，不得宣告成功或自動覆寫。

可寫入命令預設都是 preview。Redmine bug creation 也必須 opt-in。破壞性操作需要額外確認。

## 主要模組

| 模組 | 責任 |
|---|---|
| `testlink_agent_core.cli` | CLI 參數與 command routing。 |
| `testlink_agent_core.commands` | CLI command orchestration。 |
| `testlink_agent_core.mcp_server` | MCP server entrypoint 與 tool exposure。 |
| `testlink_agent_core.client` / `clients` | TestLink XML-RPC 存取。 |
| `testlink_agent_core.redmine` | Redmine API 存取與 issue payload 建構。 |
| `testlink_agent_core.reports` | Automation report parsing。 |
| `testlink_agent_core.policy` | 目標環境、允許欄位、去重與冪等規則。 |
| `testlink_agent_core.audit` | 寫入 audit record 與 retry evidence。 |
| `testlink_agent_core.output` | Console/MCP output 與敏感資訊遮罩。 |

`policy.py` 與 `audit.py` 是目前有效的安全模組。任何新的寫入行為都必須重用它們，不要另外實作一次性的 profile、dedupe、audit 或 retry 邏輯。

## 未來結構

不要只為了美觀移動模組。等 policy 與 audit 行為穩定後，core 可以再拆成：

```text
testlink_agent_core/
  integrations/
    testlink_client.py
    redmine_client.py
  reports/
    parser.py
    schema.py
  policy.py
  audit.py
```

這個 migration 必須保持 CLI 與 MCP 行為不變，並維持離線測試通過。

## 非目標

- 不把正式 Redmine 資料存成 TestLink-only 檔案。
- 不把本機 Redmine 當正式缺陷系統。
- 不自動關閉 Redmine issue。
- 不自動指派 issue 或設定 fixed version，除非 manager-owned environment 明確允許。
- 不在 log 或 MCP response 暴露 API key、devKey、token 或 password。
