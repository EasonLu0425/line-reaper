# line-reaper

LINE 群組聊天監控機器人：被動記錄群組訊息，主動掃描出「待辦事項」並推播提醒主管。

## 架構一覽

**目前真實運作中的路徑**（本repo範圍外的部分已由外部n8n workflow負責，不在這個repo裡）：

```
LINE群組/1:1訊息 → n8n workflow (外部已設定好，不在此repo範圍內)
                 → 寫入 OpenSearch (index alias: line-reaper-messages)
                 → 檔案另存 MinIO

cron定期執行:
  jobs/run_alert_scan_opensearch.py
    抓 OpenSearch 裡還沒分類過的訊息 (classified_at 為空)
    → 按房間batch丟LLM/本機claude CLI判斷 (ANALYSIS_MODE)
    → 判斷為待辦事項的訊息推播給主管 (LINE push API)
    → 成功推播後才標記 classified_at (失敗的話下次scan會連判斷帶推播一起重試)

  jobs/run_daily_summary_opensearch.py
    彙整 OpenSearch 裡當天每個房間 (或 --rooms 指定) 的訊息
    → 丟LLM/本機claude CLI產生摘要 (ANALYSIS_MODE)
    → 寫入 line-reaper-summaries index alias
    → 推播摘要digest給主管 (LINE push API)
```

**這個app不再直接收LINE webhook**，也沒有FastAPI server —— LINE的webhook網址現在指向n8n，舊版的 `/webhook` 路由、SQLite ingestion/query/alerting/summarizer 整套legacy程式碼與對應測試都已經移除（decommission完成）。這個repo現在只剩兩支排程 job（見下方第6節）負責讀OpenSearch、跑LLM分類/摘要、推播LINE訊息。

主管的LINE user_id有三種來源，依序嘗試：`MANAGER_LINE_USER_ID`（手動設定，優先權最高）→ 本機`.line_reaper_state.json`快取檔（第一次自動比對成功後寫入，之後排程直接讀這個檔案，不用每次都查OpenSearch）→ 都沒有的話才去OpenSearch比對`MANAGER_REGISTRATION_SECRET`找出對應的1:1私訊使用者，找到後立刻寫進`.line_reaper_state.json`（見下方 `app/services/manager_lookup.py` 說明）。`.line_reaper_state.json`已加進`.gitignore`，是程式自動產生的執行期狀態，不是你手動維護的設定，跟`.env`分開——想強制重新比對就刪掉這個檔案即可。不再有舊版那種「私訊機器人觸發註冊」的webhook流程，因為webhook本身已經收不到訊息了。

至於「查詢目前待辦事項現況」這類臨時性需求，已經不是LINE私訊觸發的功能了——改為由操作者自己開一個 `claude -p` session 或寫個自訂 slash command，直接對OpenSearch裡的資料做self-service查詢，這個repo不會內建這類工具。

LLM provider 支援 Anthropic / OpenAI / Gemini 三選一，或改用本機已登入的 `claude` CLI（`ANALYSIS_MODE=claude_cli`），自動偵測環境變數（見下方設定說明）。

## 前置需求

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)（Python 套件/環境管理工具）
- 一個 LINE Official Account + Messaging API channel（[LINE Developers Console](https://developers.line.biz/console/) 建立）
- Anthropic / OpenAI / Gemini 其中一個的 API key，或改用本機已登入的 `claude` CLI（擇一即可）
- 一個可連線的 OpenSearch cluster，且已經有外部 n8n workflow 把LINE訊息寫進 `line-reaper-messages` index alias（這個workflow的建置不在本repo範圍內）

## 1. Clone + 安裝依賴

```bash
git clone <this-repo-url>
cd line-reaper
uv sync --all-extras   # 安裝 production + dev(pytest等) 依賴
```

## 2. 設定環境變數

```bash
cp .env.example .env
```

編輯 `.env`：

| 變數 | 說明 |
|---|---|
| `LINE_CHANNEL_ID` | LINE Developers Console → Messaging API channel → Basic settings |
| `LINE_CHANNEL_SECRET` | 同上 → Basic settings → Channel secret |
| `LINE_CHANNEL_ACCESS_TOKEN` | 同上 → Messaging API → Channel access token（長期）發行後貼上 |
| `ANALYSIS_MODE` | 待辦事項判斷/每日摘要走同一套 pipeline（`BatchClassifier`/`opensearch_summarizer`），差別只在幫它們產生 `llm_call` 的後端：`llm`（預設，見下方 `LLM_PROVIDER`，呼叫OpenAI/Anthropic/Gemini API）或 `claude_cli`（不用付費API，改由本機已登入的 `claude` CLI subprocess 判斷，見 `app/services/llm_backend.py`）。兩種模式排程完全相同，見第6節 |
| `ANTHROPIC_API_KEY` | 要用 Claude 的話填這個 |
| `OPENAI_API_KEY` | 要用 OpenAI 的話填這個（兩個LLM key填一個就好） |
| `LLM_PROVIDER` | 留空自動偵測（anthropic > openai > gemini 優先序，看哪個key有填）；要強制指定就填 `anthropic`、`openai` 或 `gemini` |
| `LLM_MODEL` | 留空用預設 model（`app/services/classifier.py` 裡的 `DEFAULT_ANTHROPIC_MODEL`/`DEFAULT_OPENAI_MODEL`）；要換別的可以手動填，但建議用下方的設定精靈選，不用自己打字怕拼錯 |
| `MANAGER_ROLE` | 你的職位角色（例如「業務部經理」「IT維運主管」），會帶進待辦事項判斷的 prompt，讓 LLM 依你的角色判斷「這算不算我該處理的事」而不是套死一種（如系統故障）標準。留空 = 用通用判斷 |
| `MANAGER_REGISTRATION_SECRET` | 密語，`jobs/run_alert_scan_opensearch.py` 每次執行時會拿這個字串去OpenSearch比對過去的1:1私訊，找出對應的主管 `user_id`（見 `app/services/manager_lookup.py`）。**留空的話等於停用這個自動比對機制**（安全預設值），此時必須改設 `MANAGER_LINE_USER_ID` 才推得出去 |
| `MANAGER_LINE_USER_ID` | 主管的LINE user_id，手動設定的話優先權最高。留空 = 改用本機 `.line_reaper_state.json` 快取（第一次自動比對到後會寫入），快取也沒有才即時去OpenSearch比對 `MANAGER_REGISTRATION_SECRET` 找主管 |
| `OPENSEARCH_URL` | OpenSearch cluster的base URL（例如 `http://localhost:9200`），n8n workflow寫入訊息、`jobs/run_alert_scan_opensearch.py` 讀取的地方 |
| `OPENSEARCH_USERNAME` / `OPENSEARCH_PASSWORD` | OpenSearch的HTTP Basic Auth帳密，都留空 = 不送認證header |

### 用互動精靈設定 `.env`（可選，取代手動編輯）

```bash
uv run python -m jobs.configure
```

會讀目前的 `.env`（沒有就當作全空），每個欄位可以按 Enter 保留原值或輸入新的；`LLM_PROVIDER`/`LLM_MODEL` 是選單式選擇，不會打錯字。最後會列出即將寫入的內容（密鑰類欄位會遮蔽顯示）再要求確認才真的寫檔。之後要改設定，隨時重跑這支即可。

## 3. 跑測試（確認環境沒問題）

```bash
uv run pytest -q
```

應該全綠（143 個測試，含 unit/integration/e2e）。

## 4. Ingestion：由外部 n8n workflow 負責（不在本repo）

這個app本身不起server、不收webhook。LINE的webhook網址指向一個外部已設定好的n8n workflow，由它負責接收LINE事件並寫進OpenSearch（`line-reaper-messages` index alias）+ 檔案存MinIO。這個workflow的建置、部署、維護都在本repo範圍之外。

主管的身分改用「重新即時比對」：見上方 `MANAGER_LINE_USER_ID` / `MANAGER_REGISTRATION_SECRET` 說明和 `app/services/manager_lookup.py`。

## 5. 把機器人加進要監控的群組

這一步還是必要的——n8n workflow抓的還是同一個LINE Official Account的事件，機器人本身還是要被邀進要監控的群組才收得到訊息。LINE Official Account Manager（[manager.line.biz](https://manager.line.biz)）→ 你的官方帳號 → 設定 → 回應設定，確認允許加入群組聊天，接著在手機LINE把機器人邀進要監控的群組即可。

## 6. 排程背景 job

用 crontab（`crontab -e`）或任何排程器排：

```cron
0 * * * *     cd /path/to/line-reaper && uv run python -m jobs.run_alert_scan_opensearch >> /var/log/line-reaper-alert-os.log 2>&1
0 20 * * *    cd /path/to/line-reaper && uv run python -m jobs.run_daily_summary_opensearch --date $(date +\%Y-\%m-\%d) >> /var/log/line-reaper-summary-os.log 2>&1
0 */4 * * *   cd /path/to/line-reaper && uv run python -m jobs.run_document_extraction_opensearch >> /var/log/line-reaper-doc-extraction-os.log 2>&1
```

`run_alert_scan_opensearch` 抓的是OpenSearch裡「還沒被分類過」的訊息（`classified_at` 欄位為空），不是固定時間窗，所以排多勤都不會漏訊息也不會重複分類同一則。每個房間每次 scan 預設最多處理 200 則未分類訊息（`--max-batch-size` 可調）；`--fetch-size`（預設3000）是**跨所有房間**單次scan從OpenSearch抓取的總筆數上限——注意這是全域上限、不是每房間各自的上限，如果某一段時間單一房間訊息量特別大，理論上有可能把其他房間的份額擠掉，這點目前先不處理（這個bot個人/小規模使用場景下影響有限）。支援 `--dry-run`：只讀OpenSearch、不呼叫LLM、不查主管身分、不推播、也不會標記訊息為已分類：

```bash
uv run python -m jobs.run_alert_scan_opensearch --dry-run
```

`run_daily_summary_opensearch` 彙整OpenSearch裡當天（或 `--rooms` 指定房間）的訊息、產生摘要寫進 `line-reaper-summaries` index alias（doc id 為 `{room_id}:{period_start}:{period_end}`，同房間同區間重跑會冪等覆寫，不會產生重複文件），再推播摘要digest給主管。房間清單預設用 `line-reaper-messages` 上的 `room_id` terms aggregation 抓「有訊息的房間」（OpenSearch沒有獨立的rooms表）；房間顯示名稱透過 `opensearch_rooms.get_room_name` 找該房間最近一則有 `room_name` 的訊息取得（每則訊息本來就帶這個欄位，n8n ingestion時已經寫入，不需要另外查詢別的index），推播文字跟 `line-reaper-summaries` 裡都會帶上正確的房間名稱；只有LINE「room」類型（多人聊天室，非group）本身在LINE平台上就沒有名稱概念，這種房間會維持顯示 `room_id`，不是bug。同樣支援 `--dry-run`：只讀OpenSearch、不呼叫LLM、不查主管身分、不推播、也不會寫入摘要：

```bash
uv run python -m jobs.run_daily_summary_opensearch --date $(date +%Y-%m-%d) --dry-run
```

`run_document_extraction_opensearch` 幫還沒處理過的檔案類訊息（`message_type` 為 `file`/`image`/`video`/`audio`，且 `extracted_doc_type` 欄位為空）用LLM猜出可能的客戶名稱和文件類型（例如「報價單」「合約」「訂單」），寫進訊息本身既有的 `extracted_customer`/`extracted_doc_type` 欄位——猜測時會抓同房間、該訊息前後24小時內的文字訊息當作上下文（因為檔案訊息本身常常沒什麼資訊量，例如 `IMG_20260101.jpg`，反而是旁邊有人說「附上A公司的報價單」才是真正線索），這樣以後用 `/line-search` 找檔案時能查到更有意義的結果。排程頻率設每4小時一次即可，這個功能不是時間敏感的（新檔案晚幾小時被標記也沒差），4小時大致能兼顧「積壓不要拖太久」跟「不要為了即時性浪費LLM呼叫」。同樣支援 `--dry-run`：只讀OpenSearch、不呼叫真的LLM（用空的字串替代品）、也不會寫入 `extracted_customer`/`extracted_doc_type`：

```bash
uv run python -m jobs.run_document_extraction_opensearch --dry-run
```

## 專案結構

```
app/
  config.py          .env → Settings
  line/
    client.py           LINE Messaging API封裝（push/reply）
  models/
    classifier.py       ClassifierResult（LLM分類輸出schema）
    document_extraction.py  ExtractionResult（檔案metadata提取LLM輸出schema）
  opensearch/
    client.py           OpenSearch REST API薄封裝 (search/update_doc/index_doc)
  repositories/
    opensearch_messages.py    OpenSearch訊息讀取/標記已分類
    opensearch_rooms.py       OpenSearch房間清單聚合 + 房間顯示名稱查詢
    opensearch_summaries.py   OpenSearch摘要寫入
  services/
    opensearch_alerting.py  LLM batch分類 → 依classified_at狀態機 → 推播
    manager_lookup.py       找主管user_id：MANAGER_LINE_USER_ID > .line_reaper_state.json快取 > 即時比對OpenSearch 1:1私訊(找到後寫入快取)
    classifier.py       LLM wrapper (Anthropic/OpenAI/Gemini三provider)
    llm_backend.py        依 ANALYSIS_MODE 組出 llm_call：llm→classifier.default_llm_call，claude_cli→claude_cli.build_claude_cli_call
    claude_cli.py          本機 `claude` CLI subprocess 包成 llm_call（ANALYSIS_MODE=claude_cli 用）
    opensearch_summarizer.py  每日房間摘要生成，寫入 line-reaper-summaries
    notifier.py           組推播文字 + Notifier/NullNotifier/NoManagerNotifier
    document_search.py     關鍵字提及 → 同房間附近時間點的檔案關聯查詢
    document_extraction.py  檔案類訊息 → 抓同房間附近文字上下文 → LLM猜客戶名稱/文件類型並寫回
jobs/
  configure.py                    CLI: 互動式 .env 設定精靈
  run_alert_scan_opensearch.py    CLI: 定期掃描OpenSearch並推播待辦提醒
  run_daily_summary_opensearch.py CLI: 定期從OpenSearch產生並推播每日摘要
  run_document_extraction_opensearch.py CLI: 定期為檔案類訊息打上LLM猜測的客戶名稱/文件類型標籤
tests/                  unit / integration / e2e
```
