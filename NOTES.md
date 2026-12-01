# Google 試算表 × Apps Script × playwright-cli：技術與踩雷整理

TVCA 公關組 2026 年 10～11 月做三套系統時累積的做法和踩過的坑：
**活動報到 Web App**（晚宴桌次版、上下午排座版，現場 2～3 台電腦同時報到）、**Dashboard 每日自動填表**、**自動填表的監控視窗**。
這份只講技術，不含任何系統的連線資訊。括號裡的日期是當時發生的時間。

> 給 Claude Code：做 Apps Script、試算表自動化、playwright-cli 相關的事之前先讀這份。
> 「規則」是驗證過的做法，照做；「坑」是發生過的事故，動手前確認自己不會踩到。範例腳本在 `examples/`。

---

## 1. 整體分工

```
同事 ──直接改表──▶  Google 試算表  ◀──讀寫──  Apps Script（後端）
                                              ├─ doGet：網頁（報到 app） ◀── 現場電腦的瀏覽器（google.script.run）
                                              ├─ 定時觸發：每天自動填表（呼叫 Meta 等官方 API）
                                              └─ doPost：收本機程式回寫 ◀── 本機 Python ◀── playwright-cli 讀沒有 API 的後台

playwright-cli 另外兩個用途：把程式貼進 Apps Script 編輯器並部署；對已部署的網頁做實機測試
```

- **試算表是資料庫也是人工介面**：同事照常在表上改字、加人，程式要容忍這件事（插欄、搬列、複製整列、加篩選）
- **寫入邏輯集中在 Apps Script**：本機程式只負責「拿到數字」，交給 doPost 寫，規則只寫一份
- **有官方 API 就用 API**，沒有才用瀏覽器讀畫面（電子豹本來用瀏覽器登入後台，每天被登入過期和驗證碼卡住，改 API 後問題全部消失）

---

## 2. Apps Script：網頁應用程式

**規則**

- 部署設定：**執行身分「我」、存取權「所有人」**。使用者不用登入 Google，app 用擁有者的權限讀寫試算表，把關靠密碼
- **瀏覽器只能呼叫一個函式 `api()`**，裡面用白名單對應到各功能；其他函式名稱都以底線結尾（Apps Script 規定 `google.script.run` 叫不到底線結尾的函式）
- **兩種密碼**：修改密碼（全部操作）、檢視密碼（只能讀）。限制寫在伺服器端，不靠畫面藏按鈕
- 密碼、權杖、試算表 ID 都放**指令碼屬性**（專案設定 → 指令碼屬性），程式碼裡沒有。換正式表只改 `SHEET_ID`，網址不變、不用重新部署

```javascript
const VIEWER_METHODS = ['load'];               // 檢視密碼能用的操作

function api(method, password, args) {
  // 對應表放在函式裡面：Apps Script 依檔案順序載入，寫在最外層時其他檔的函式可能還沒定義
  const methods = { load: load_, checkin: checkin_, update: update_, add: add_, remove: remove_ };
  try {
    const auth = checkPassword_(password);
    if (auth.denied) return auth.denied;
    if (!Object.prototype.hasOwnProperty.call(methods, method)) throw fail_('ERROR', '不支援的操作：' + method);
    if (auth.role === 'viewer' && VIEWER_METHODS.indexOf(method) < 0) throw fail_('READ_ONLY', '檢視密碼不能修改資料');
    return Object.assign(methods[method](args || {}), { role: auth.role });
  } catch (e) {
    return { ok: false, code: e.code || 'ERROR', message: String(e.message || e) };   // 錯誤也回物件，前端好處理
  }
}

function checkPassword_(password) {
  const props = PropertiesService.getScriptProperties();
  const admin = props.getProperty('APP_PASSWORD'), viewer = props.getProperty('VIEW_PASSWORD');
  const deny = (message) => ({ denied: { ok: false, code: 'AUTH', message } });
  if (!admin) return deny('尚未設定密碼');
  if (password === admin) return { role: 'admin' };
  if (viewer && password === viewer) return { role: 'viewer' };
  const cache = CacheService.getScriptCache();               // 錯誤次數限制：10 分鐘內錯 30 次就擋
  const fails = Number(cache.get('pwFails') || 0) + 1;
  cache.put('pwFails', String(fails), 600);
  if (fails > 30) return deny('密碼錯誤次數太多，請 10 分鐘後再試');
  Utilities.sleep(500);
  return deny('密碼不正確');
}
```

- 頁面拆多個 `.html`，`Index.html` 用 `<?!= include_('Styles') ?>` 組起來：
  `function include_(name) { return HtmlService.createHtmlOutputFromFile(name).getContent(); }`
- 個資（聯絡人、信箱、電話）讀進來就丟，不放進回傳給瀏覽器的資料

**坑**

- 網址帶 `/macros/u/1/s/…`（瀏覽器登入多個 Google 帳號時會被轉過去）→「很抱歉，目前無法開啟這個檔案」。錯在 Google 那層，重新部署沒用。用乾淨網址；現場電腦用**不登入 Google 的 Chrome 設定檔**（不要用無痕：關視窗會丟掉記住的密碼和還沒送出的報到）（11/07）
- 活動結束後網頁應用程式還開著，有網址和密碼就看得到名單：要封存部署作業，或把 `SHEET_ID` 改回測試表

---

## 3. Apps Script：讀寫試算表

**規則**

- **欄位靠第 1 列標題找，不寫死第幾欄**。同事插欄、搬欄都不會壞：

  ```javascript
  const COLS = { name: '姓名', co: '公司機構', table: '安排位置', id: '固定編號', time: '報到時間' };
  function snapshot_(sh) {
    const grid = sh.getRange(1, 1, Math.max(sh.getLastRow(), 1), sh.getLastColumn()).getValues();  // 一次讀整張
    const header = grid[0].map(String);
    const col = {};
    Object.keys(COLS).forEach((k) => { const i = header.indexOf(COLS[k]); if (i >= 0) col[k] = i; });
    return { sh, grid, col };
  }
  ```

- **認人用自己補的「固定編號」欄**（隱藏），不用列號、不用「項目」欄（同事常用 `=row()-1`，排序或插列就變）。
  同事複製整列會讓編號重複：讀取時發現重複，第二筆自動換新編號
- 缺的欄第一次讀取時**自動補在最右邊**，設成純文字格式（`setNumberFormat('@')`，時間才不會被轉成日期）
- **補欄後要把既有篩選的範圍延伸過去**，不然有人用篩選選單排序時新欄不跟著動，編號就對不上人：

  ```javascript
  function extendFilter_(sh) {
    const filter = sh.getFilter();
    if (!filter) return;
    const range = filter.getRange(), lastCol = sh.getLastColumn();
    if (range.getLastColumn() >= lastCol) return;
    const criteria = [];
    for (let c = range.getColumn(); c <= range.getLastColumn(); c++) {
      const cr = filter.getColumnFilterCriteria(c);
      if (cr) criteria.push([c, cr]);
    }
    filter.remove();
    const next = sh.getRange(range.getRow(), range.getColumn(), range.getNumRows(), lastCol - range.getColumn() + 1).createFilter();
    criteria.forEach(([c, cr]) => next.setColumnFilterCriteria(c, cr));   // 原本的篩選條件套回去
  }
  ```

- **網頁送來的字串擋公式**：`= + - @` 開頭的前面加 `'`，長度上限 300 字

  ```javascript
  function clean_(v) {
    const s = String(v == null ? '' : v).trim().slice(0, 300);
    return /^[=+\-@]/.test(s) ? "'" + s : s;
  }
  ```

- **不覆蓋人工填的值**：自動填表只寫空白格，人工優先
- **程式不指定儲存格格式**：要百分比就寫「9.3%」字串讓試算表自己認
- 新增列插在最後一位資料的下一列（尾端空白列之前），新列才在篩選範圍內，勾選框和下拉選單會帶過來；公式從上一列用 `getFormulasR1C1()` 抄
- 有下拉驗證「拒絕無效輸入」的欄，程式只寫選項內的值（不然直接丟錯）
- 每個寫入動作記一列到 `_操作紀錄` 分頁（時間、哪台電腦、動作、姓名、內容、編號），現場出狀況先看這裡
- 試跑模式：指令碼屬性 `DRY_RUN=true` 時全部寫到 `_試跑` 分頁，正式分頁一格不動，比對過再切正式

**坑**

| 坑 | 後果 | 做法 |
|---|---|---|
| 插入新列預設沿用**上一列**的格式 | 上一列是百分比時，瀏覽數 686 顯示成 68600%（10/30） | 數值格式照抄同類的人工列 |
| 用 `deleteRow` 刪被篩選藏起來的列 | 不生效也不報錯 | 先拿掉篩選條件，刪完套回去 |
| 有篩選時 `moveRows`、`insertRowBefore` | 實測可用，隱藏狀態跟著列走 | 被藏起來又改成要顯示的列，要重新套用篩選才看得到 |
| 有人在表上按「排序」 | 用列順序代表座位順序的設計整個亂掉 | 活動當天只能篩選不能排序；或乾脆不靠列順序（另開欄存位置） |
| 名單旁的統計表用固定列範圍（`COUNTIF($M$2:$M$58)`） | 程式搬列會讓統計算錯 | 先看表上有沒有這種公式，有的話設計成不搬列 |
| 紀錄分頁的日期存成日期格式 | 別的程式用「第 2 列有沒有日期」判斷是不是資料分頁，被誤判 | 紀錄用的日期存純文字 |
| 重打 A 欄文字 | 儲存格上的超連結被洗掉 | 改字前先記下連結，改完貼回去 |
| 下載成 xlsx 看分頁名稱 | 名稱裡的斜線被拿掉（`10/26~11/08` → `1026~1108`），判斷錯命名格式 | 看試算表本身 |

---

## 4. Apps Script：多台電腦同時寫入

**規則**

- **所有寫入都包在 `LockService` 裡排隊**，**拿到鎖之後重讀一次表再找列**（別台電腦剛搬過列、加過人也不會寫錯人）
- **佔鎖越短，尖峰越不塞車**：開試算表（最慢）在拿鎖之前，寫紀錄在放鎖之後；紀錄用 `appendRow`，不會互蓋，不用排隊

  ```javascript
  function withLock_(fn) {
    const lock = LockService.getScriptLock();
    if (!lock.tryLock(20000)) throw fail_('BUSY', '其他電腦正在寫入，請再試一次');
    try { const r = fn(); SpreadsheetApp.flush(); return r; }
    finally { lock.releaseLock(); }
  }
  function withSheet_(fn) {
    const sh = listSheet_();                       // 開表：鎖外
    const logs = [];
    const result = withLock_(() => { const snap = snapshot_(sh); snap.logs = logs; return fn(snap); });   // 鎖內重讀
    writeLogs_(sh, logs);                          // 紀錄：鎖外
    return { sh, result };
  }
  ```

- 前端的佇列積了好幾筆，**合併成一次呼叫**送出（一次排隊），單筆失敗不影響其他筆
- 兩台可能同時改同一欄時，前端帶「預期舊值」，伺服器發現已被改過就回 `CONFLICT` 請使用者確認，不默默蓋掉
- 寫入完成後直接回傳最新名單，畫面馬上跟表一致
- 定時觸發和 doPost 可能撞在一起（例如都排 10:00）：doPost 用 `lock.waitLock(240000)` 等對方跑完

**實測**（三台瀏覽器同時連線）：三台各報到 10 人，10 秒內 30 筆全部寫入、無遺漏；其他電腦 2～7 秒（平均約 5 秒）看到更新。

---

## 5. Apps Script：前端（HtmlService）

**規則**

- **樂觀更新＋佇列**：按下報到先改畫面，動作進佇列（存 `localStorage`），背景依序送；斷線時留在佇列，恢復後補送。
  只有「要對最新資料操作」的動作（改座位、增刪人）才要求連線
- 畫面一律畫「伺服器資料疊上還沒送出的動作」，不要只畫伺服器資料（不然佇列裡的報到會閃掉）
- **每 2 秒同步一次**（分頁在背景時 15 秒）。伺服器算名單的雜湊值，前端帶上次的值，沒變就只回 `unchanged`，省流量
- 每次寫入遞增一個世代編號，**丟掉「寫入前就出發」的舊讀取結果**，畫面才不會閃回舊狀態
- `localStorage` 的 key 加專案前綴（`dinner.queue`），同一台電腦開兩個 app 不會互蓋；讀寫包 `try/catch`（隱私模式會丟錯）
- **純邏輯（搜尋、排序、檢查）單獨一個檔、不碰 DOM**，本機測試才能直接載入（見第 7 節）

**坑**

| 坑 | 後果 | 做法 |
|---|---|---|
| 提示框用 `<dialog>.showModal()` | 焦點離開搜尋框，注音第一個音會掉 | 提示用一般元素，打字／Enter／Esc／點別處都會關 |
| 舊版 Safari（15.3 以前）不支援 `<dialog>`，遮罩陰影寫在元素本身 | 整頁變暗（11/07 同事的電腦） | 遮罩只放在 `[open]`、明寫 `dialog:not([open]) { display:none }`、補 polyfill。測法：WebKit 瀏覽器裡刪掉 `HTMLDialogElement.prototype.showModal` 模擬 |
| 自動化測試打不出注音組字 | 輸入法問題測不到 | 上線前請人實際用注音打幾個名字 |
| 拖曳靠近邊緣會自動捲動 | 實機測試算的落點偏掉 | 計算落點前先固定捲動位置 |

---

## 6. Apps Script：定時觸發、doPost、部署版本

**最重要的一件事：不同入口跑的程式版本不一樣**

| 入口 | 跑哪個版本 | 改了程式之後 |
|---|---|---|
| 定時觸發（每日排程） | **最新存檔** | 存檔就生效 |
| 網頁應用程式 doGet／doPost | **部署當時的版本** | 要「部署 → 管理部署作業 → 編輯 → 版本：建立新版本」才生效（網址不變，1～2 分鐘後） |

改到 doPost 會呼叫的函式卻沒建新版本，本機回寫就還在跑舊邏輯。**不要「新增部署作業」**：會多一個網址，大家開的還是舊的。

**定時觸發**

```javascript
// 只給 atHour 的話 Google 會在那一小時內隨機挑一分鐘；加 nearMinute(0) 才會落在整點前後 15 分鐘
ScriptApp.newTrigger('dailyRun').timeBased().everyDays(1).atHour(10).nearMinute(0).inTimezone('Asia/Taipei').create();
```

- 排程掛在**安裝它的帳號**底下。換帳號再裝一次＝兩份排程、每天跑兩次。一律用同一個帳號（公會帳號）裝
- 只在工作日做事：程式裡自己判斷星期和假日清單（觸發條件本身不分工作日）
- 從選單裝排程時，結尾的提示視窗在自動化瀏覽器裡有時畫不出來，執行停在「已暫停」——排程其實已建好，關掉提示即可

**doPost（給本機程式回寫用）**

```javascript
function doPost(e) {
  const reply = (obj) => ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
  let body;
  try { body = JSON.parse(e.postData.contents); } catch (_) { return reply({ ok: false, error: 'invalid json' }); }
  const secret = PropertiesService.getScriptProperties().getProperty('WEBAPP_SECRET');
  if (!secret || body.secret !== secret) return reply({ ok: false, error: 'unauthorized' });
  if (body.action === 'status') return reply(statusReport_());     // 給監控視窗的唯讀狀態
  const lock = LockService.getScriptLock();
  lock.waitLock(240000);                                            // 跟定時觸發撞在一起時排隊
  try { /* 寫入 */ } finally { lock.releaseLock(); }
  return reply({ ok: true });
}
```

本機這邊（Python）：

```python
req = urllib.request.Request(url, data=json.dumps(dict(payload, secret=secret)).encode(), headers={'Content-Type': 'application/json'})
# 網頁應用程式回 302 轉址到結果頁，urllib 會自動改用 GET 跟過去拿結果（curl 要加 -L）
# 會跟定時觸發撞在一起排隊，timeout 給長一點；逾時重送一次（只寫空白格，重送不會蓋掉）
with urllib.request.urlopen(req, timeout=400) as r:
    result = json.load(r)
```

**重的讀取用快取**：讀 90 幾個分頁的日期要 50 秒，用 `CacheService` 快取 6 小時，平常一次約 4 秒（快取上限 6 小時、每個值 100KB）。

**部署前後**

- 部署前確認線上跟本機**逐字一致**（`examples/gas_ui.py verify`）
- 改版前把線上版存一份到 `_封存/apps-script_<日期>_<原因>/`（`gas_ui.py backup`）
- 要在正式表做 API 沒有的一次性操作（刪列、改屬性），暫時加一個 `OneOff.gs`，跑完線上和本機都刪；裡面有密碼時不能部署

---

## 7. 本機測試：假的 SpreadsheetApp

改程式後先在本機跑，不用連網、不用帳號，幾秒跑完幾十項。做法：用 Node 的 `vm` 把 `.gs` 載進一個放了假物件的沙盒。

```javascript
const vm = require('vm'), fs = require('fs');
const sandbox = {
  console, Date,
  SpreadsheetApp: { openById: () => book, flush() {} },              // book：自己寫的假試算表（grid 二維陣列＋getRange/setValue/moveRows…）
  PropertiesService: { getScriptProperties: () => ({ getProperty: (k) => ({ SHEET_ID: 'test', APP_PASSWORD: 'pw', VIEW_PASSWORD: 'view' })[k] }) },
  LockService: { getScriptLock: () => ({ tryLock: () => true, releaseLock() {} }) },
  CacheService: { getScriptCache: () => ({ get: () => null, put() {} }) },
  Utilities: { getUuid: () => 'id' + Math.random(), formatDate: () => '11/10 18:00:00', sleep() {},
               computeDigest: (_, s) => s, base64Encode: (s) => require('crypto').createHash('md5').update(s).digest('hex'),
               DigestAlgorithm: { MD5: 'md5' }, Charset: { UTF_8: 'utf8' } },
  HtmlService: {},
};
vm.createContext(sandbox);
for (const f of ['Main.gs', 'Sheet.gs']) vm.runInContext(fs.readFileSync(`apps-script/${f}`, 'utf8'), sandbox, { filename: f });
const api = (method, args, pw = 'pw') => JSON.parse(JSON.stringify(sandbox.api(method, pw, args)));
// 之後：每個測試前重建假試算表，呼叫 api('checkin', {...})，檢查 grid 的內容
```

- 前端純邏輯檔（`AppLogic.html`）：把 `<script>` 裡的內容取出來，同樣用 `vm` 載入測
- 假試算表只做程式用到的方法；測到沒做的方法會直接報錯，提醒你補
- 用真實資料測（例如 Dashboard 的分頁）：把下載的 xlsx 轉成 JSON 放 `test/fixtures/`，**不要放暫存資料夾**（10/27 那份被系統清掉，那幾天的專門檢查就再也跑不了）；含個資的不要傳出去
- 會寫入的實機測試要另外對**測試表**跑（第 10 節）

---

## 8. playwright-cli 基本功

| 指令 | 用途 |
|---|---|
| `playwright-cli -s=名稱 open <網址> --persistent` | 開一個有名字的瀏覽器 session；`--persistent` 用持久設定檔，**登入狀態關掉瀏覽器也記得** |
| 加 `--headed` | 有畫面。只在要人登入時用，其他時候無畫面（有畫面時使用者打字會跑進去） |
| `playwright-cli -s=名稱 tab-list`／`tab-select N`／`tab-new <網址>`／`tab-close N` | 管分頁；`tab-list` 每行有網址，可以拿來找特定分頁 |
| `playwright-cli -s=名稱 --raw run-code --filename=x.js` | 在頁面跑一段 `async page => {...}`，回傳值印在最後一行 |
| `playwright-cli list --json` | 有哪些 session、開著沒、有沒有畫面 |
| `playwright-cli -s=名稱 close` | 用完就關 |

**規則**

- `x.js` 的寫法：`async page => { ...; return JSON.stringify(結果); }`。Python 端取**最後一行**再 `json.loads` 兩次（外層是 `--raw` 印出的字串）：

  ```python
  lines = [l for l in out.splitlines() if l.strip()]       # 前面偶爾多幾行事件訊息，結果在最後一行
  try:
      result = json.loads(json.loads(lines[-1]))
  except ValueError:                                         # 腳本出錯時最後一行是錯誤訊息不是 JSON
      raise RuntimeError('瀏覽器腳本出錯：' + ' '.join(lines)[-200:])
  ```

- **`run-code` 環境沒有 `setTimeout`、`require`、`process`**：等待用 `page.waitForTimeout(ms)`；密碼這類東西在 Python 端讀好，寫進暫存檔的 JS 裡傳進去，用完立刻刪，不要印出來
- 一個來源一支 JS，各自回傳 `{ 資料..., errors: [] }`；一個來源出錯不影響其他來源
- session 剛開機喚醒時偶爾開不起來：關掉殘留的、等 30 秒重試，最多 3 次
- 判斷 Chrome 視窗還在不在**不能看程序**（按掉最後一個視窗後程序還留著），用 `list --json` 的 `headed` 加 `tab-list`

---

## 9. playwright-cli：上傳程式、部署 Apps Script

沒辦法用 clasp（Google 官方 CLI，要開 Apps Script API）時，用瀏覽器直接操作網頁編輯器。範例：`examples/gas_ui.py`（`open`／`upload`／`verify`／`backup`／`deploy`），Mac、Windows 都能跑。

**原理**

- 編輯器是 Monaco：讀 `monaco.editor.getEditors()[0].getModel().getValue()`，寫 `setValue(code)`，再按 `ControlOrMeta+s` 存檔
- 檔案列表是 `role=option`，名稱用正規表示式比對（後面跟著換行和圖示字元）
- 部署：按「部署」→「管理部署作業」→「編輯」→ 版本選「建立新版本」→ 填說明 →「部署」→ 等「已成功更新部署作業」

**規則與坑**

| 坑 | 後果 | 做法 |
|---|---|---|
| 新增檔案後馬上寫入 | 編輯器還停在前一個檔，**把前一個檔整個蓋掉**（10/23） | 確認編輯器內容是新檔預設內容（`function myFunction()`／空白 HTML）才寫 |
| 點已存在的檔案沒切過去 | 寫錯檔 | 寫入前比對開頭 12 個字跟本機一致；所以「改到檔案開頭」時會被跳過，要另外處理 |
| 左側導覽列被滑鼠撐開 | 擋住檔案列表，點錯 | 每次點檔案前先把滑鼠移到畫面中間 |
| 有畫面的編輯器開著，使用者在打字 | 字跑進程式碼（11/04 一個「ˋ」、11/06 一個「門」），帶著部署後網頁應用程式每次呼叫都 `ReferenceError` | **部署前逐檔逐字比對**，不一致就不部署；操作完讓編輯器失去焦點；平常無畫面開 |
| 寫完沒確認 | 不知道真的存進去沒 | 寫完重新整理頁面，再逐檔讀回來比對 |
| 專案設定頁的按鈕點不到 | — | 用頁面 JS `element.click()` |
| 編輯器分頁直接導去設定頁 | 卡在「離開網頁？」 | 開新分頁去設定 |
| 按鈕靠中文名稱找 | 帳號介面是英文就找不到 | 帳號介面用繁體中文，或改成英文名稱 |
| `appsscript.json` | 編輯器預設不顯示 | 專案設定勾「在編輯器中顯示 appsscript.json」後手動貼 |

**讀試算表內容（不經 Apps Script）**：在已登入的頁面裡 `fetch('/spreadsheets/d/<ID>/gviz/tq?tqx=out:csv&sheet=<分頁>')`。
坑：同一欄混數字和文字時，少數那種讀成空白（11/24）；列數多時讀不完整（279 列只吐 33 列）。要完整就用 Apps Script 讀，或下載 xlsx。

---

## 10. playwright-cli：實機測試網頁應用程式

範例：`examples/e2e.py`（`open` 開瀏覽器並登入、`run` 在登入後的頁面跑測試腳本）。

**原理**

- Apps Script 網頁跑在 iframe 裡，名稱是 `userHtmlFrame`：`page.frames().find(f => f.name() === 'userHtmlFrame')`
- 在 iframe 裡直接呼叫後端，不用點畫面：

  ```javascript
  const api = (method, args) => frame.evaluate(({ method, password, args }) => new Promise((ok, no) => {
    google.script.run.withSuccessHandler(ok).withFailureHandler((e) => no(new Error(String(e)))).api(method, password, args || {});
  }), { method, password: PASSWORD, args });
  ```

- 要測現場操作就真的打字、按 Enter、拖曳（`frame.fill`、`frame.press`、`page.mouse.down/move/up`）
- 多台同時：開 3 個 session（`t1`～`t3`），Python 用多執行緒同時下指令，量寫入有沒有遺漏、別台多久看到

**規則**

- **會寫入的測試只對測試表跑**：測試表是正式表的副本，加一列「測試來賓」；測試腳本第一步讀名單，沒有這列就拒絕執行
- 測完要還原（取消報到、恢復改過的欄位）；寫一支 reset 腳本
- 唯讀檢查（載入正常嗎、人數對嗎）可以對正式環境做，但只用**檢視密碼**登入
- 用沒登入 Google 的瀏覽器 session 測（跟現場電腦一樣）

---

## 11. playwright-cli：讀後台數字、自動填表

給沒有 API 的平台（LINE 官方帳號後台、OakMega、Firstory 等）。架構：

```
排程（每個工作日 10:00）→ run_local.py
   ├─ 確認網路通了（電腦剛喚醒時 Wi-Fi 常還沒連上，最多等 3 分鐘）
   ├─ 確認瀏覽器 session 開著（沒開就無畫面開同一個持久設定檔，跑完關掉）
   ├─ playwright-cli run-code fetch_A.js → { 數字..., errors }
   ├─ playwright-cli run-code fetch_B.js → ...       （各來源互不影響）
   ├─ 官方 API 的來源直接用 Python 呼叫
   └─ POST 給 Apps Script doPost 寫回試算表；有錯誤就通知人
```

**在頁面裡拿數字的四種方法**（由穩到不穩）

1. **呼叫網站自己的 API**：頁面已登入，同網域的 `fetch('/api/...')` 會自動帶 cookie
   ```javascript
   await page.goto('https://後台網址/account/xxx', { waitUntil: 'domcontentloaded' });
   const data = await page.evaluate(async () => (await fetch('/api/insight/contacts?from=...')).json());
   ```
2. **攔截頁面載入時自己發的請求**：先掛 `waitForResponse` 再 `goto`
   ```javascript
   const resp = page.waitForResponse((r) => r.url().includes('/broadcast-list/'), { timeout: 45000 });
   await page.goto(listUrl, { waitUntil: 'domcontentloaded' });
   const json = await (await resp).json();
   // GraphQL 的網站用 request().postData() 裡的 operationName 分辨是哪一支
   ```
3. **用頁面存的權杖呼叫 API**（例如 `sessionStorage` 裡的 accessToken）：要等它切換到正確的工作區再用；**權杖不印出來、不存下來**
4. **讀畫面上的表格**：最容易因改版壞掉，只在前三種都不行時用

**規則**

- **讀不到就報錯，不要回 0**：Firstory 改版後欄位名稱變了，程式每天寫 0，監控還亮綠燈（11/20～24）。欄位名稱用前綴比對可以撐過「加了字尾」這種小改版（11/06）
- 監控把 0 當成「沒填好」
- 數字要先跟人工填的核對過一次口徑（例如「好友數」是累計加入還是扣掉封鎖），核對過的算法寫進註解
- 只寫空白格，重跑、補跑都安全
- 一天只開需要的那幾頁，跟人工打開來看一樣；不呼叫跟這件事無關的內部 API

---

## 12. 登入、驗證與合規

- 登入狀態留在 playwright-cli 的持久設定檔裡，腳本只取數字，不經手帳密
- **登入頁有「上次使用的登入方式」這種不用帳密的按鈕，程式自己點**；要密碼、簡訊／QR 驗證、圖片驗證碼，就停下來通知人
  - 坑：登入頁是 `domcontentloaded` 之後才畫出按鈕，要 `waitFor` 等它出現再點（11/02、11/03 數到 0 個按鈕就放棄了）
  - 坑：提示泡泡跟按鈕不在同一層，從泡泡往上找會找不到；按鈕直接用名稱找（11/05、11/06）
- 需要人登入時，**自動開一個有畫面的瀏覽器視窗**，每個平台一個分頁、帶到最前面；只發通知或顯示小紅點，使用者找不到地方登入（11/13）
- **不繞過驗證、不改 User-Agent、不做任何規避偵測的事**。LinkedIn 認出自動化瀏覽器後每次回 403＋Cloudflare 真人驗證（11/13 起），繼續讀有讓管理員帳號被限制的風險，11/17 停用改人工；合規的路是申請官方 API
- 電子豹的後台登入 cookie 固定 24 小時、常遇到 reCAPTCHA，改用官方 API（寫信申請金鑰）後就沒這些問題
- 接著第三方服務的帳號（例如 LINE 官方帳號的 Messaging API 由 OakMega 管）：**不要重發 token／secret、不要改 Webhook**，第三方的功能會壞
- 讀後台時**不要把憑證印出來**，只看欄位名稱或前幾個字元

**密碼、權杖存哪裡**

- Apps Script 端：指令碼屬性
- 本機：Mac 鑰匙圈／Windows 認證管理員。範例：`examples/secret.py`（`set` 隱藏輸入、`check` 只說有沒有和幾個字）
- **不寫進檔案、指令、對話**。直接把權杖寫在指令裡會被 Claude Code 的安全檢查擋下
- Mac 坑：`security add-generic-password -w`（不接值、跳提示貼上）最多收 128 字，長權杖會被截斷；要用 `-w "$(pbpaste)"`，存完清空剪貼簿

---

## 13. 排程與監控

**排程**

| | Mac | Windows |
|---|---|---|
| 工具 | launchd（`~/Library/LaunchAgents/*.plist`） | 工作排程器（`schtasks`） |
| 工作日 10:00 | plist 的 `StartCalendarInterval` 每個 Weekday 一組 | `schtasks /Create /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 10:00 /TR "..."` |
| 立刻跑一次 | `launchctl kickstart gui/$(id -u)/<label>` | `schtasks /Run /TN <名稱>` |
| 睡眠中錯過 | 喚醒後補跑（所以要等網路） | 任務設定勾「錯過排定時間後儘快執行」 |

- Mac 坑：**背景排程讀不到「桌面」資料夾**，要把程式複製到 `~/Library/Application Support/<名稱>/` 再跑；改了程式要重新複製（重跑安裝腳本）
- Mac 坑：抓取正在跑的時候重跑安裝腳本，`bootout` 會把它砍掉（11/13）
- Mac 坑：用 `osascript` 跳通知時，訊息要當參數傳，不要拼進 AppleScript 字串（訊息有雙引號就語法錯誤、通知跳不出來，11/10、11/12）
- 每次執行先印 `=== 時間 開始`，監控和人工查 log 都靠這行切段
- 同一件事只讓**一台電腦**排程

**監控視窗**

- 本機一個只聽 `127.0.0.1` 的小伺服器（Python）＋ Chrome `--app` 模式開的視窗（像獨立 app，有自己的設定檔）
- 試算表狀態：伺服器向 doPost 送 `{action:'status'}`（唯讀）；網址和密鑰只在 Python 端，不送到網頁
- 本機狀態：讀 log
- 擋其他網站送來的請求：檢查 `Host`，POST 要帶自訂標頭
- 畫面每 20 秒問本機；本機上班時間 5 分鐘、排程前後每分鐘、其他時間 30 分鐘問一次雲端
- 使用者回饋過的設計：
  - **要一直在**：視窗不見約 2 分鐘內自己在背景開回來，不搶焦點；真的不想看就「收起到下個工作日」（11/06）
  - **有錯誤時標題直接寫「今天的抓取有 N 個錯誤」**，不要先說「都填好了」（11/13）
  - **前幾天沒填好的也要列**：只看今天的話，抓取失敗那天過了就沒人知道（11/24）
  - **填 0 不算填好**（11/24）
  - 只監控需要的東西（社群貼文），不需要的（活動報名數）不列（11/03）

---

## 14. Windows 注意

| 狀況 | 做法 |
|---|---|
| `python3` 打開 Microsoft Store | 用 uv 跑：`uv run --python 3.11 python 腳本.py`，缺套件加 `--with 套件名` |
| 中文變亂碼、`UnicodeDecodeError: 'cp950'` | 開檔、subprocess 都指定 `encoding='utf-8'`；終端機可先設 `PYTHONUTF8=1` |
| Python 呼叫 `playwright-cli` 找不到 | npm 裝的是 `playwright-cli.cmd`，用 `shutil.which('playwright-cli')` 取完整路徑 |
| PowerShell「已停用指令碼執行」 | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| 程式比對永遠不一致 | 檔案被轉成 CRLF（git autocrlf）。比對前 `.replace('\r\n', '\n')`；git 加 `.gitattributes`：`* text eol=lf` |
| 存檔快捷鍵 | playwright 用 `ControlOrMeta+s`，Mac、Windows 通用 |
| Mac 鑰匙圈（`security`） | Windows 用 `keyring` 套件（存在認證管理員）：`uv run --with keyring python ...` |
| 路徑有空白、中文 | 整串加雙引號 |
| launchd | 工作排程器（第 13 節） |

`examples/` 的三支腳本已經處理上面這些（在 Mac 上實測過；Windows 上還沒實際跑過）。

---

## 15. 新專案檢查清單

**開始前**
- [ ] 試算表的標題列確認好；看有沒有固定範圍的統計公式、下拉驗證、篩選（決定能不能搬列、能寫什麼值）
- [ ] 複製一份測試表，加「測試來賓」列
- [ ] 指令碼屬性：`SHEET_ID`（先指測試表）、密碼或密鑰；本機密碼存鑰匙圈／認證管理員

**每次改程式**
- [ ] 本機測試全過
- [ ] 上傳 → 線上跟本機逐字比對一致 → 才部署（建新版本，不是新增部署作業）
- [ ] 部署後等 1～2 分鐘，用檢視密碼開一次確認
- [ ] 改到 doPost 用到的函式，記得建新版本；只改定時觸發用的，存檔就生效

**上線**
- [ ] 實機測試對測試表跑過（含多台同時、斷線補送）
- [ ] 請實際使用的人操作一次（注音、列印這類自動化測不到的）
- [ ] `SHEET_ID` 改正式表，檢視密碼確認人數
- [ ] 現場電腦用不登入 Google 的 Chrome 設定檔

**結束後**
- [ ] 封存部署作業或把 `SHEET_ID` 改回測試表
- [ ] 把這次的新規則和坑補進專案的 `CLAUDE.md`
