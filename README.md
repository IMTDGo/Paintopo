# Paintopo

**中文** | [English](#english)

直接在高模上畫出佈線的重拓樸工具，分成兩種模式：

- **點**：仿 Maya Quad Draw，用點和 Shift 補面；從邊界的邊拉出來的一條面，放開後可以像 Bezier 曲線一樣拉彎；
  Shift 複選邊界的邊（Shift+雙擊像 Maya 一樣選一段 / 一整條）一起擠出、接到別的邊界，選一整圈封閉的邊就能填洞；
  左鍵拖點、邊、面就是移動，拖到別的點上會吸過去合併。
- **面**：畫導引線，任何封閉的區域都會自動填成四邊形；兩圈之間畫一條線就 bridge，洞裡點一下就填洞。
- 兩種模式都有：Alt+左鍵視角切片（沿下刀的地方長一圈面）、右鍵**刀子**（Enter 沿線切開網格）、Ctrl+Shift 標記刪除、
  B 切換**背面剔除**（背對鏡頭的面只剩線框，也選不到）。

兩種模式都在 **Retopo Mode** 裡：用側邊欄（N > Paintopo）最上面的開關切換，**按 Tab 離開**。
按鍵可以在 Edit > Preferences > Add-ons > Paintopo（展開）裡改。

支援 **Blender 5.2 以上**（5.2、5.3 測試過），以擴充套件（Extension，`blender_manifest.toml`）的格式發佈。
目前版本 **1.2.2**。

## 教學影片

[![Paintopo 教學影片（YouTube）](docs/tutorial-video.jpg)](https://youtu.be/k-Qcj2KVfnY)

**[在 YouTube 看完整教學（6 分鐘）](https://youtu.be/k-Qcj2KVfnY)**：從安裝開始，每個功能依序示範一次，
英文旁白和字幕，畫面右側列出每一步要按的鍵。
在 Blender 裡，側邊欄 N > Paintopo 最下面的 **Video Tutorial** 按鈕也會開這支影片。

三分鐘的無旁白快速版，左下角即時顯示按到的鍵（畫面文字是英文）：

https://github.com/user-attachments/assets/306a5a6b-322d-4335-b474-36623a7e30f9

## 安裝（Blender 5.2 以上）

到 [Releases](https://github.com/IMTDGo/Paintopo/releases) 下載 `paintopo-1.2.2.zip`（或在 repo 根目錄用下面的指令自己打包），拖進 Blender 視窗，或用
Edit > Preferences > Get Extensions，右上角 ⌄ 選單 > **Install from Disk…**。
已經裝了舊版的話，直接裝新版會覆蓋，不用先移除，也不用重開 Blender。

打包（在 repo 根目錄執行；會先驗證 manifest，並自動排除 `__pycache__`）：

```powershell
& "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" --factory-startup --command extension build --source-dir paintopo --output-dir .
```

## 啟動：Retopo Mode

1. 選取高模（或之前建出來的 `<高模>_retopo` 物件），在側邊欄 N > Paintopo 按最上面的 **Retopo Mode**。
   直接按下面的 **Point / Face** 按鈕也可以，就以那個模式進入；F3 搜尋 "Retopo Mode" 也行。
2. 進入時選著 mesh 就直接拓樸它，填進按鈕下面的 **Source** 欄位。
   沒選 mesh 的話 Retopo Mode 先開著、Source 欄位變紅等你挑：在欄位裡選，或**從 Outliner 把高模拖進欄位**，挑好就開始。
   工具執行中換 Source 欄位的物件，會存好目前的導引線、換成新的物件重開。
3. 開著的時候側邊欄的 Retopo Mode 按鈕是按下去的狀態。再按一次，或按 **Tab** 就離開；
   用 Blender 左上角的模式選單（或 Ctrl+Tab）切到 Edit / Sculpt… 也會先離開 Retopo Mode。
   **Esc 和右鍵不會離開**（Esc 是取消、右鍵是刀子）。
4. 拓樸時新建的物件（`<高模>_retopo`）一律放進 **Paintopo** collection（Outliner 裡是綠色），沒有就自動建一個。
   已經有 `<高模>_retopo` 的話沿用它（不管它在哪個 collection）。
5. 進入工具後，3D 視窗會出現**彩色外框**（點：綠、面：藍），上方有一個面板：
   - 第一列是 `PAINTOPO  1 Point  2 Face` 分頁，點分頁切換模式；
   - 分頁下面是目前模式的狀態和按鍵說明（英文）：按鍵畫成鍵帽和滑鼠圖示，按下的鍵是綠色；
     `hold` = 按住、虛線箭頭 = 按住拖曳、`×2` = 雙擊、上下箭頭 = 滾輪。
   - **拖 PAINTOPO 左邊的 ⠿ 把手可以移動面板**（不會拖出 3D 視窗；雙擊把手回到原位）；
     **拖右下角的斜線把手可以縮放**（50%～200%，游標停上去會變綠；雙擊回到 100%，拖到一半 Esc / 右鍵還原）。
     偏好設定裡也有 Hint Panel Size 和 Reset Hint Panel（位置、大小一起還原）。
   - 面板預設放在 Blender 標題列 / 工具設定列下面、左邊工具列和右邊側邊欄中間，不會和 Blender 的按鈕疊在一起。
   - 再點一次目前的分頁可以收起 / 打開說明；收起後這次開 Blender 都維持收起。
   - 只有分頁那一列會擋點擊；說明的部分點下去照樣畫在模型上，滑鼠移到說明上面時說明會變淡。
6. 側邊欄的模式按鈕只有在工具執行中才會亮；執行中按另一個模式按鈕會直接切換，不會再開一個工具。
7. 側邊欄有 **Backface Culling** 按鈕（和 B 鍵一樣），新加的面擋住視線時隨時可以關掉背面：
   開著時背對鏡頭的面只畫線框，而且**選不到**（滑鼠停上去不會亮、點下去是在正面加點；只連在背面上的點也一樣）。
   側邊欄不列按鍵，按鍵看上方面板。
8. 側邊欄有**面數統計**：Retopo 網格目前的頂點、邊、面、三角面數。面模式有預覽時多一塊 **After fill (preview)**，
   顯示按 Enter 填下去之後的總數和會多幾個（相鄰區域共用的邊界、接在既有網格邊界上的點不重複算）；
   Ctrl+滾輪改密度、畫線、刪線時馬上跟著更新。
9. 側邊欄最下面的 **Video Tutorial** 按鈕會用瀏覽器開 YouTube 上的[教學影片](https://youtu.be/k-Qcj2KVfnY)。

再次進入工具時，網格和還沒建面的導引線都會接著用，可以直接接在舊網格的邊界上繼續畫。

## 共通操作

| 輸入 | 動作 |
|---|---|
| 1 / 2，或點上方分頁 | 切換點 / 面模式 |
| Tab | **離開 Retopo Mode**（離開後可用 Blender 的 Ctrl+Z 一次復原整段） |
| B | **背面剔除**開 / 關（側邊欄也有按鈕）：背對鏡頭的面只剩線框，點、邊、面都選不到、吸不到、刷不到，點下去照樣在正面加點 |
| Ctrl + 滾輪 | 面模式：密度；點模式：筆刷大小（編輯曲線時是那條面的密度） |
| Shift + 滾輪 | 平滑筆刷大小（兩種模式共用同一個大小） |
| 滾輪、中鍵、按著 Alt 的滑鼠鍵 | 交給 Blender 轉動、平移、縮放視角（Maya 鍵位可用）。例外：兩種模式的 Alt + 左鍵都是視角切片（Maya 鍵位的 Alt + 左鍵轉視角在工具裡不能用，Alt + 中 / 右鍵照常） |
| 側邊欄、工具列、右上角導航球 | 工具執行中照樣可以點（滑鼠事件交給它們，鍵盤快捷鍵照樣有效） |
| Enter | 有刀子的點時先沿刀線切開；否則面模式：把所有封閉區域建成面；點模式：結束正在編輯的那條面、填選起來的洞 |
| Ctrl+Z / Backspace | 工具內復原（最多 64 步）。Ctrl+Z 不管滑鼠在哪都由工具處理；Ctrl+Shift+Z 在工具執行中不作用 |
| Esc | 取消：先取消刀子的點，再清掉點模式的選取；拖曳到一半（拉面、畫線、平滑、切片、標記）是取消那一下。**不會離開工具** |
| 右鍵 / 右鍵拖曳 | **刀子**（見〈刀子〉）。拖曳到一半按右鍵 = 取消那一下；面模式右鍵在導引線上是刪掉那一段。**不會離開工具** |
| Alt + 左鍵拖曳 | 兩種模式都是視角切片（見〈視角切片的規則〉） |
| Ctrl + Shift + 左鍵 | 兩種模式都是標記點 / 邊 / 面、放開才刪（規則見點模式） |

按鍵表：Edit > Preferences > Add-ons > Paintopo 展開，分 General / Point mode / Face mode 三塊。**每個按鍵都可以改**：
點按鍵的按鈕，再按新的按鍵或滑鼠鍵（可以加 Ctrl / Shift / Alt）；滑鼠的動作旁邊有 **Drag** 開關
（打開 = 要按住拖曳才算，例如切片）。和別的按鍵重複時那一列會寫 `Same key as: …`；每列右邊的箭頭還原那一個，
Reset All Keys 全部還原。上方面板一律顯示這裡設定的按鍵。

## 點模式（Maya Quad Draw 風格）

| 輸入 | 動作 |
|---|---|
| 左鍵點表面 | 新增一個點 |
| 左鍵拖曳頂點 / 邊 / 面 | 沿表面移動（游標停在邊、面上時那條邊、那個面會亮；拖邊、面就是那幾個點一起移動）；**靠近別的頂點會吸過去**（完全重疊、黃圈 + `merge`；要拉開到 1.5 倍距離才放開，不會抖），吸住時放開 = 合併，沒吸住放開不合併 |
| Shift 停在幾個點之間 | 綠色預覽一個 quad，Shift + 左鍵建立；按住拖曳一路補（只用既有的點） |
| Shift 停在網格邊界的邊上 | 那條邊**變黃色、兩端白點**（游標離邊在螢幕上約 11px 內；Shift 要在網格上或正好在邊上按下，在邊外按下是黃色平滑）；按住往外拉，從那條邊長出一條面，**只沿這一條一路往前長**（每格最多轉 45°，不會換到別的邊），放開後跳出 **Free / Precise** 切換、預設 Precise = 可編輯的曲線（見下節）。**拉到別條邊界的邊上**（那條邊變黃色、綠色預覽接過去的那一格）就不再往前長，放開就接上那條邊。只點一下、沒拉出去不會長面；拉到一半按 Esc / 右鍵取消 |
| Shift 停在網格邊界旁 | 旁邊有既有的點時，綠色預覽接到那些點的面；離邊遠、旁邊也沒有點的空白處不會憑空長面（那裡是平滑筆刷） |
| Shift 停在既有的面上 | **白色平滑**：白圈，Shift + 左鍵拖曳平滑內部（邊界不動） |
| 在網格外按下 Shift | **黃色平滑**：黃圈，邊界一起平滑（沿著邊界順，比 115° 還尖的角不動；邊界不會越刷越往內縮）。**按下 Shift 的那一刻就鎖定**，不用先按左鍵；網格繞到模型背面時，背面那些被高模擋住的面不算「在網格上」；就算按在邊界的邊外面幾 px 也一樣（離邊 2px 內算按在邊上）。Shift 按著不放就一直是黃色平滑，移到邊上、點旁邊也不會跳出抓邊 / 補面；放開 Shift 才解除。唯一的例外是幾個點之間（有綠色補面預覽）照樣補面 |
| Shift + 左鍵點邊界的邊 | **選取**那條邊（橘色）；再點一次取消；一條一條點就一直加選。**只有按住 Shift 才會選取；不按 Shift 點一下（沒拖）任何地方 = 取消全部選取**（點邊、點面、點空白處、點模型外都一樣，點在表面上照樣加一個點；Ctrl+Z 點和選取一起回來）。只選得到邊界的邊（只有一邊有面），只點一下不會長面。最後點的那條是下一次雙擊的起點 |
| Shift + 雙擊邊界的邊 | **像 Maya**。起點 = 上一條 Shift 點 / 雙擊選起來、**現在還選著**的邊。雙擊**沒選的**邊：有起點 → 從起點到這條**中間那段全部選起來**（連續雙擊就一段一段接下去）；沒有起點 → 順著佈線選**一整條**。雙擊**已選的**邊：有起點 → 起點到這條之間**已選的全部取消**；沒有起點 → 這條所在的**一整條全部取消**（所以同一條雙擊兩次 = 選起來再取消）。起點和這條不在同一條佈線上時，當作沒有起點。怎麼走看選取按鈕選的走法（下面兩列） |
| 左鍵拖曳已選的邊（不按 Shift） | 選起來的邊一起移動，和拖點一樣會吸附、合併；選取還在 |
| 選取按鈕 | 有選邊時出現在**最後選的那條邊旁邊**（和 Free / Precise 一樣的按鈕）：**已選幾條**（一整圈時加 `closed loop`）和兩個按鈕：**Follow Flow**（照四邊形的佈線走，碰到轉角就停，像 Maya 的 edge loop）、**Whole Border**（沿著連在一起的邊界一路走，佈線亂的地方也選得到）。剛雙擊完就換的話，用新走法重選那一次；之後自己又點過就只換之後的走法。選的走法會記住 |
| Shift + 拖曳已選的邊 | 選了 2 條以上時，**選的邊一起往外擠出**（圖一那種）：跟著游標一排一排長出去，每排都貼著表面；拖曳中滾輪改排距；放開左鍵才建，Esc / 右鍵取消。**拖到別條邊界附近**時會檢查那條邊界夠不夠長：夠就從 Free 預覽變成 **Precise 預覽**（直接畫出接上去的結果，兩端各用選的邊數接上），放開就接起來；不夠的話（例如只有 2 條邊、或碰到轉角）狀態列寫「that border can't take them」，維持 Free。選一整圈拖到另一圈 → 接成一段管子（兩圈段數不同時差偶數才行） |
| Enter（選了一整圈封閉的邊） | **填洞**：預覽用橘色畫出填法，Enter 建。照洞的形狀選填法（圓的：外圈一圈 quad + 中間格子；長的 / 淚滴形：切成 4 段當四邊形填），每個點沿高模法線投影，**貼著表面的曲率**。邊數是奇數時沒辦法全用 quad，狀態列會寫出來。選的是一塊網格的**外框**（面在圈裡面，不是洞）不會填，狀態列寫 `not a hole` |
| Esc（有選取時） | 清掉選取（不會離開工具） |
| Ctrl 停在邊上 | 黃線預覽整圈 edge loop，Ctrl + 左鍵插入 |
| Ctrl + Shift | 紅色標示游標下的點 / 邊 / 面（優先順序：點 > 邊 > 面；面在螢幕上很小時，游標在面中間就選面；邊很短時（例如很密的一圈邊），游標在邊中間就選邊） |
| Ctrl + Shift + 左鍵 | **先標記，放開左鍵才刪**；按住拖曳連續標記同一種東西；標記中按 Esc / 右鍵取消 |
| Alt + 左鍵拖曳 | **視角切片**：畫一條線，沿著攝影機看的方向切過高模，在下刀的地方**長一圈面**（一排 quad，繞到模型背面接回來）。線經過好幾個獨立的部分（例如好幾根柱子）就各自一圈。不動既有的網格。拖曳中白線是畫的線（淡線往兩邊延長 = 切面的位置），黃線和白點是要長的那圈面（模型背面那段比較淡）；**游標旁邊用大大的黃色數字顯示這圈有幾個面**（好幾圈時寫「faces, N rings」）；拖曳中滾輪調 quad 大小，數字跟著變；放開左鍵才建，Esc / 右鍵取消。太短（約 8px 內）不建 |
| 右鍵 / 右鍵拖曳 | 刀子（見〈刀子〉） |

刪除的規則：

- 刪面、刪點之後，因此沒有面的邊和沒有邊的點一起清掉，不會留下黃點。
- 刪邊：邊界上的邊刪掉它的面；兩側都有面的邊把兩個面合併。整圈 loop 都標起來就等於拿掉那圈 loop（插 loop 的反向操作）。
- 刪孤立的點：直接刪掉。

### 拉出來的一條面：用曲線編輯

Shift 從亮起來的邊拉出來的一條面，放開左鍵後在終點旁邊跳出 **Free | Precise** 兩個按鈕（點按鈕切換；Tab 現在是離開 Retopo Mode）：

- **Precise**（預設）：顯示一條橘色曲線，面沿曲線重新排（下面的規則）。
- **Free**：回到放開左鍵前一刻、拉出來的樣子（沒有曲線、不重排）。切回 Precise 會回到切換前的曲線（含已經拉過的把手）。
- 做別的事（點別處、Enter、切換模式、離開工具）就照目前選的那個定案，按鈕消失；Ctrl+Z 回到拉之前。

Precise 的曲線：

- 起點（黃點）是起始邊旁既有面的中心；終點（黃點）：
  - 沒接到別的邊：最後一個面的中心，沿表面拖，這條面跟著變長變短；
  - 接到別的邊：那條邊旁既有面的中心，最後一排就是那條邊。
- **拖起點（或接上的終點）**：那條邊跟著游標走，周圍的既有網格用**軟選取**一起帶過去
  （smoothstep 衰減，半徑約 1.6 個寬度，滑鼠停在點上時會畫出範圍的圈），接縫才不會突然折一下。另一端不會動。
- 白色把手控制離開 / 到達的方向和彎度。
- 面沿曲線重新排列，第一排就是起始邊。沒接上時寬度等於起始邊，曲線拉長會自動多長幾排；
  兩端都接上時，中間的排數 = 曲線長度 / 密度，寬度從起始邊漸變到終點邊。
- Ctrl + 滾輪調整這條面的密度。
- 點其他地方（這一下只用來結束）、按 Enter、切換模式或離開工具時就定案，曲線消失，之後不能再回來編輯。
  按著 Shift / Ctrl 點其他地方的話，結束後照樣執行那個動作。
- Ctrl+Z 會回到上一次拉動之前（曲線和被軟選取帶動的網格都還原）；拖到一半按 Esc / 右鍵取消那次拖動。

### 視角切片的規則

- 切面 = 包含畫的那條線、朝攝影機看的方向的平面（透視視角是過眼睛的扇形，正交視角是沿著看的方向）。
- 切面和**高模**的交線就是那一圈：繞到模型背面接回來；高模有開口（例如脖子底下）的話是一段，到開口為止。
- 只圍線經過的那幾圈：線底下打到高模的地方在哪一圈上就圍哪一圈。切面碰到、但線沒經過的地方（例如另一隻手）不圍；
  好幾個獨立的部分（好幾根柱子、眼球）線都畫過的話各自一圈（狀態列會顯示幾圈、幾個面）。
- 長出來的是一排正方形的 quad，**切口在這排面的正中間**：沿著切口等距取點，再沿著表面往兩側各推半個 quad。
  quad 大小 = 目前的密度（和 Ctrl+滾輪的密度一樣），拖曳中滾輪可以再調大 / 調小，下一次切片沿用。
  面都朝外、點都在高模表面上；每圈從線經過的地方開始取點。
- 線底下有既有的網格也不切它：新的一圈是獨立的面，之後可以 Shift 從它的邊界拉出面、拉到別條邊上接起來，
  Ctrl 插 loop、Ctrl+Shift 刪，白 / 黃平滑都照常。
- 畫在模型外（線底下沒有高模）：什麼都不建。
- 面模式也一樣：Alt + 左鍵拖曳就是切片，長出來的圈可以直接拿來畫導引線、bridge。

### 刀子（點模式、面模式都有）

- 右鍵點一下 = 加一個刀子的點；右鍵按著拖一段再放開 = 一次加兩個點（一條直線）。同一個位置連按兩下不會重複加點。
- 點靠近既有的頂點會貼上去，在模型上就貼在高模表面。游標和最後一個點之間有一條淡線，表示下一刀的位置。
- 粉紅色粗線是會切開的地方、粉紅方塊是切點；狀態列寫有幾個點、會切開幾個面。
- **Enter 才切**：沿著刀線把經過的面切開（新的點投回高模表面），一個復原步驟；Esc 取消。
- 只切看得到的面；刀線停在面中間的那一截不切（不留懸空的點）。
- 刀線在螢幕上離頂點很近（4px 內，而且不到那條邊長的 12%）就直接經過那個頂點，不留細細的一條面；其他地方完全照畫的線切。
- 面模式：右鍵在導引線上是刪那一段，其他地方才是刀子；Enter 先切，再按一次 Enter 才建面。

## 面模式（封閉區域自動填面）

| 輸入 | 動作 |
|---|---|
| 左鍵拖曳 | 畫導引線 |
| 左鍵點一下導引線 | 在那裡加一個黃點（線切成兩段）；游標停在線上會先出現一個白點，表示點下去加在哪 |
| 右鍵點導引線 | **刪掉那一段**（兩個節點之間的那條線）。游標停在線上時，那段會墊一條白色粗線亮起來、狀態列顯示 `RMB: delete this segment`；刪掉後沒有線的節點一起拿掉，區域跟著重算，Ctrl+Z 可還原。既有網格的邊界、模型背面看不到的線不會被刪；不在線上的右鍵是刀子 |
| 畫線、平滑到一半按 Esc / 右鍵 | 只取消那一下（那條線不要了 / 網格回到平滑前），工具不離開 |
| Ctrl + 拖曳黃點 | 移動節點（按著 Ctrl 時游標下的黃點會變大變白），連到它的線會跟著平滑變形；放到別的節點上就合併。不按 Ctrl 從黃點上拖是畫新線 |
| Ctrl + 右鍵點節點 | **刪掉那個節點**（按著 Ctrl 時游標下的節點會亮）：剛好接兩條線就把兩條接成一條；接三條以上（T 字、十字）就連那幾條線一起刪。Ctrl+Z 還原 |
| Alt + 左鍵拖曳 | 視角切片，和點模式一樣（拖曳中滾輪調密度、大字顯示面數，放開長一圈，Esc 取消） |
| Ctrl + Shift + 左鍵 | 標記既有網格的點 / 邊 / 面（紅色），按住拖曳連續標記，放開才刪；Esc / 右鍵取消 |
| 右鍵（不在導引線上） | 刀子（見〈刀子〉） |
| 淺藍點 | 貼在既有網格邊界頂點上的節點，位置跟著那個頂點，不能拖 |
| Shift 停在既有的面上 | **白色平滑**：白圈，Shift + 左鍵拖曳平滑內部（邊界不動），和點模式一樣 |
| 在網格外按下 Shift | **黃色平滑**：黃圈，邊界一起平滑；Shift 按著不放就一直是黃色，放開才解除。貼在邊界上的淺藍點和接到它的導引線會跟著頂點走，區域照樣找得到 |
| Shift + 滾輪 | 筆刷大小 |
| 兩圈封閉的邊界之間畫一條導引線 | **Bridge 預覽**：例如兩次視角切片長出來的兩圈，從上面那圈的下緣畫到下面那圈的上緣，就預覽一段管子把兩圈接起來（和其他區域一樣是建面前的格線預覽），Enter 建。排數 = 線長 / Quad Size，形狀跟著那條線彎；兩圈段數不同時中間一排轉接（差偶數才行，差奇數鋪紅線、狀態列寫原因）。那兩圈上只能有這條線 |
| 在封閉的洞裡點一下 | **填洞預覽**（圖三、四那種：網格圍出來的洞），再點一下取消；用畫的把整個洞圈起來也行（那條線不會留下來）。填法和點模式的填洞一樣，貼著表面的曲率。只認洞（網格圍住的空白），網格外框、繞柱子一圈的邊界不算 |
| Enter | 有刀子的點時先切；否則把所有封閉區域建成面 |

畫得粗略也沒關係：

- 線頭畫過頭、和別條線交叉時，以交點為節點，多出來的短線頭（40px 內）會自動剪掉。
- 線頭沒碰到時，28px 內會吸附到節點、網格邊界頂點，或別條線的中段（形成 T 字）。
- 兩條線在中段交叉就在交點切開。
- 線跨過深的凹槽或輪廓、在螢幕上和另一條線重複交叉時，只算第一次；極短的碎線和疊在一起的線會自動清掉。
- 從既有網格的邊界頂點畫出去、再畫回邊界，那段網格邊界也算一條邊，可以直接圍出新區域。

依區域的角數（轉角 > 40° 才算角）選擇填法：

| 角數 | 填法 |
|---|---|
| 4 | 規則格子（對邊段數相同） |
| 3、5、6、7、8 | 每邊中點連到中心，切成 N 塊四邊形 |
| 2 | 兩邊各切一刀，變成四邊形 |
| 1 | 淚滴形，周長切成 4 段當四邊形 |
| 0（圓） | 外圈一圈四邊形環 + 中間一塊格子 |

所有區域的分段數一起解一個整數問題（各邊段數 ≈ 長度 / Quad Size，並滿足每種填法的等式）。
沒有共用邊的幾群區域分開解，解過的結果記起來，畫面上沒動到的區域不用重算：導引線很多、有填不起來的紅色區域時也不會越畫越卡。
解不出來時（數值計算失敗）那次預覽先不顯示，狀態列寫 `preview failed`，工具不會被關掉，下次進來也進得去。
用四邊形填滿的區域外圈段數一定是偶數，取整卡住時會自動把相關的邊 ±1 再解。
共用的邊自動同段數；接在既有網格上的邊固定用原本的段數。

有區域照轉角算出來的形狀解不出來時（例如三角形的一邊是只有 1 段的網格邊），會改當成四邊形再解
（角不夠就補轉得最多的節點，有別條線接進來的節點優先）。
四邊形的一組對邊被固定成不同段數時（例如上下兩邊都是既有網格的邊，6 段對 4 段），會在中間插 **3 → 1 轉接**
（每組讓段數差 2，差很多時分到好幾排，同一排的轉接不相鄰），狀態列寫 `3-to-1 N`。只在一般填法解不出來時才用，
對得上的區域照原本的格子。差奇數段，或排數放不下轉接時還是不行，就先拿掉它，其他區域照樣填。
**填不起來的區域整塊鋪半透明紅色，紅框畫在導引線上面**（之前紅框被橘色導引線蓋住，只看得到沿網格邊的那一段）。
狀態列也會寫「N can't fill (red)」。

## 檔案

| 檔案 | 內容 |
|---|---|
| `paintopo/operators.py` | Modal operator（模式切換、按鍵分派、Tab 離開、工具內復原、提示面板拖曳 / 縮放、背面剔除）、Retopo Mode（開關、Source 欄位、Paintopo collection、切到別的模式時自動離開）、側邊欄面板、場景設定 |
| `paintopo/point_mode.py` | 點模式：補 quad 搜尋、從邊界長面、拖點吸附、Shift 複選邊界的邊（Maya 雙擊、Follow Flow / Whole Border、選取面板）/ 一起擠出 / 接到別的邊界 / 填洞、edge loop、標記刪除、平滑筆刷（含邊界） |
| `paintopo/knife.py` | 兩種模式共用的刀子：點、刀線和網格的交點、經過頂點、預覽、沿線切開 |
| `paintopo/mesh_tools.py` | 兩種模式共用的拾取（點 / 邊 / 面）和 Ctrl+Shift 標記刪除 |
| `paintopo/keymap.py` | 按鍵設定：預設按鍵、把使用者改的按鍵翻譯成工具認得的事件、Drag、衝突檢查、雙擊判斷、提示面板大小 |
| `paintopo/prefs.py` | 偏好設定：可以改的按鍵表（按鍵擷取、Drag 開關、還原）、提示面板大小 / 位置 |
| `paintopo/brush.py` | 兩種模式共用的平滑筆刷（白 / 黃、筆刷大小、畫圈） |
| `paintopo/slice_cut.py` | 兩種模式共用的視角切片（含拖曳手勢、預覽、大字面數）：從螢幕上的線算切面、算切面和高模的交線（numpy，百萬個三角形每次約 45 ms）、挑出線經過的那幾圈、照密度取點、沿表面往兩側推出一排 quad（預覽和實際建立用同一份）、建面 |
| `paintopo/strip_edit.py` | 點模式拉出來的一條面：擬合成 Bezier、沿曲線重排（可接到另一條邊）、拖錨點 / 把手、軟選取 |
| `paintopo/face_mode.py` | 面模式：吸附、交叉切分、點線加節點、節點拖曳、Ctrl+右鍵刪節點、Alt 切片、Ctrl+Shift 刪除、接既有網格、找封閉區域、整數求解、兩圈之間 bridge、點 / 圈洞填洞、Shift 平滑、填不起來的紅色 |
| `paintopo/patterns.py` | 整數問題求解（加權最小平方 + 逐一取整 + 奇偶修正）、四邊 / N 邊 / 圓形填法、填洞（照形狀選填法）、兩圈之間的 bridge（段數不同時 3 → 1 轉接） |
| `paintopo/core.py` | 純演算法（只用 mathutils）：重取樣、平滑、切割、交點、Coons patch、Bezier 擬合 |
| `paintopo/surface.py` | 高模 BVH：raycast、最近點、沿法線投影 |
| `paintopo/retopo.py` | retopo 網格（bmesh）：快照復原、可見頂點、邊界迴圈、寫入與焊接、平滑（邊界用 Taubin） |
| `paintopo/capture.py` | 視角換算（含介面縮放）、滑鼠筆畫擷取 |
| `paintopo/draw.py` | GPU 繪製：3D 疊圖、模式外框、上方面板（鍵帽 / 滑鼠圖示、拖曳把手、縮放把手；預設避開標題列 / 工具列 / 側邊欄） |
| `paintopo/blender_manifest.toml` | Blender 擴充套件描述檔 |

## 測試結果（2026-12-18）

### 背景 Blender 5.2（隔離的使用者資料夾）

模擬滑鼠事件（假視角）跑的自動測試，22 組共 545 項全部通過：

| 測試 | 內容 |
|---|---|
| 面模式（球面） | 線頭畫過頭 20px 的四邊形 → 1 個區域、線頭剪掉；T 字沒碰到 15px → 自動接上；Ctrl 拖曳 / 合併節點；離開再進來接在舊網格邊上；三角形、五邊形、圓、檸檬形都能填；建出的面全是 quad、沒翻面、沒重複頂點 |
| 點模式（球面） | 點 4 點 → Shift 補 quad；離邊遠的空白處是筆刷、不會憑空長面；Shift 停在邊上 → 邊亮起來；只點一下不長面（也不多一個復原步驟）；往外拉一格 → 長一格；拖曳時游標繞到別的邊界也不會從那裡長；拉到一半 Esc 取消；拖出 4 格 → 曲線編輯：拖終點多長幾排、拉起點把手往上彎（起始邊不動）、Ctrl+滾輪變密、Ctrl+Z 回到拉之前、點別處結束且不多一個點；Ctrl+Shift 拖過 3 個面 → 放開前一個都沒刪、放開後刪掉且沒有留下點和邊；Esc 取消標記；刪角上的點、刪孤立點；整圈 loop 標起來 → 拿掉那圈（6 → 3 面，全是 quad）；平滑：網格上邊界不動、網格外邊界誤差 0.037 → 0.009 且角不動；面在螢幕上只有 12px 時，邊照樣亮得起來、拉得出一條面，Ctrl+Shift 在面中間選到面 |
| Operator 按鍵 | 1 / 2 切換、不寫 Blender 標題列、狀態列有模式和按鍵、滾輪 / Alt / 中鍵放行（點模式的 Alt+左鍵除外）（面模式的 Alt+左鍵是切片，點一下沒拖什麼都不切）、Enter、Ctrl+Z、拖到視窗外仍持續收事件；Esc 不離開，右鍵不離開而是刀子的點、Esc 取消刀子，Tab 離開；側邊欄面板沒在執行 / 執行中都畫得出來，沒有 Quad Size / Relax |
| 效能（猴頭 Subdivision 3，31,488 面） | 6 橫 6 直交叉線 → 25 個區域全部可填；每筆最多 179 ms；150 面無翻面 |
| Operator 真實路徑（整數滑鼠座標，每個事件後跑一次繪製程式） | 兩種模式全部操作；從亮起來的邊拉一條面再拉曲線；拉到一半放開 Shift 再按 Esc → 只取消這次拉動，工具不會離開；Ctrl+Shift 放開才刪；點分頁切換、再點收起說明（分頁不跑位）、分頁列擋點擊、說明底下照樣能點；雙擊事件、側邊欄 / 導航球放行、Ctrl+Shift+Z 攔截 |
| 整數求解 | 各種周長的圓（54 種）、各種邊長的三角形（64 種）都有解 |
| 視角切片 | 球面上沒有網格的地方畫一條直線 → 預覽 1 個封閉圈、還沒建；切口在這排面正中間（兩側各一排點，中線離切面 2.4e-4），繞到背面，預覽分成看得到的 79 段、背面的 107 段；放開 → 62 個 quad 繞一圈（124 點、186 邊、兩圈邊界、每條橫邊兩個面共用）、全部朝外、在表面上（6.7e-8）、邊長 0.099～0.101（密度 0.1）、一個復原步驟；Ctrl+Z 還原。拖曳中滾輪往上 → 62 → 101 面，下一次沿用；Esc、右鍵取消；太短、畫在模型外不建。線底下有 3×3 網格 → 那 9 個面不動，另外多一圈。長出來的圈：Shift 亮邊、拉出一條面；Ctrl 預覽插 loop；Ctrl+Shift 刪一個面；白色平滑不動邊界、黃色平滑把抖動的邊界順過（0.753 → 0.432）、還在表面上；面模式照常。三根獨立的柱子、橫線畫過三根 → 3 圈各 16 個 quad、朝外、各自繞自己那根（離半徑 3.6e-4）；畫過兩根 → 2 圈。開口的平面 → 一段 20 個 quad、從一邊到另一邊。104 萬個三角形的球：第一次 113 ms，之後每次移動滑鼠 45 ms，放開建 124 個面 50 ms |
| 黃色鎖定（網格繞到背面） | 球的背面有一塊網格、正面另一塊：正面沒有網格的地方按 Shift → 兩種模式都鎖黃色、黃圈；移到正面的網格上還是黃色；放開解除；在正面網格上按 → 白色；正面空白處 Shift+左鍵 → 黃色平滑（以前背面的面會讓這裡變成白色、不鎖定） |
| 面模式加點、拖點、平滑（球面） | 游標停在導引線上 → 出現加點的白點；點一下 → 多一個節點、多一段線、區域還是 4 個角、可以 Ctrl+Z；點空白處什麼都不加；不按 Ctrl 游標停在黃點上不會亮、從黃點上拖是畫一條新線（黃點不動）；Ctrl+拖黃點 → 移動 0.10、兩條線端點跟著；網格上 Shift → 白色平滑，內部誤差 0.046 → 0.006、邊界不動；網格外 Shift → 黃色，移到網格上還是黃色，邊界誤差 0.037 → 0.005、角不動，放開 Shift 解除；Shift+滾輪改筆刷大小、和點模式共用；貼在邊界上的節點跟著頂點走（誤差 0）、區域照樣填；平滑到一半 Esc 完全還原；填不起來的區域鋪紅色（面積和外框相符）、紅框畫在導引線上面 |
| 面模式右鍵刪線段（球面） | 四邊形的 4 條線：游標停在下緣 → 那一段亮起來、狀態列提示右鍵刪除，離開線就不亮；右鍵 → 剩 3 條、區域沒了、4 個角的節點還在、多一個復原步驟，Ctrl+Z 還原；空白處右鍵什麼都不刪、加一個刀子的點（Esc 取消）。中間加一條橫線 → 2 個區域，右鍵刪中間那段 → 回到 1 個區域、照樣填得起來。節點旁邊、偏向某一段 → 刪的是那段，同一個節點上的其他 3 段都在。畫線到一半右鍵 / Esc → 那條線取消、不多線也不留節點；平滑到一半右鍵 → 網格回到平滑前。既有網格的邊界（2 條邊界導引線）、模型背面的線右鍵不會刪（變成刀子的點）。Operator：右鍵在線上 → 工具不離開、少一段，Backspace 還原；畫線到一半右鍵 / Esc → 工具不離開；不在線上的右鍵 → 刀子、工具不離開 |
| 接邊、軟選取、黃色平滑（球面） | 從左塊的邊拉到右塊的邊 → 預覽接上、放開後兩端接起來、排數 = 距離 / 密度、只剩一圈邊界；拖起點：起始邊移動 0.089、隔一欄 0.071、再隔一欄 0.036、另一端完全不動，Ctrl+Z 全部還原；拖接上的終點只動右塊；Ctrl+滾輪兩端不動；網格外按 Shift → 黃色平滑，移到邊上還是平滑、按下去不長面，放開 Shift 才解除；邊外 8px 按 Shift → 黃色、不亮邊；邊內側（面上）按 Shift → 邊亮起來；點和點中間按 Shift → 照樣預覽補面；拖曳中放開 Shift 不會殘留鎖定 |
| Shift 鎖定、Free / Precise（球面） | 3×3 網格：邊外 6px 按 Shift → 鎖黃色、移到網格上還是黃色、按左鍵是平滑不長面；邊外 1px（正好在邊上）按 → 邊亮；面上按 → 邊亮；網格外點和點之間 → 照樣預覽補面。拉一條面 → Precise（曲線、重排過）+ 兩個按鈕；點 Free 按鈕 → 網格和放開前一刻完全一樣、沒有多一個復原步驟；點 Precise 按鈕 → 回到一樣的 Precise；按鈕不會多加一個點；做別的事 → 照 Free 定案、按鈕消失；Ctrl+Z 回到拉之前；Precise 時點別處、Free 時 Enter 都會關掉按鈕 |
| 填面（重現使用者截圖） | 上方一排舊網格、兩個貼在網格邊界頂點上的節點拉出 5 個區域；密度從 0.06 掃到 0.0066（22 段），5 個區域每一段都填得起來；貼在 1 段網格邊上的三角形改當四邊形填 |
| 點模式選邊、擠出、填洞（球面） | Shift 停在邊界的邊上會亮；Shift+點 → 選取（不長面）、再點一條加選、點已選的取消；Shift+雙擊第 5 條 → 和最近的已選邊之間全選（4 條）。拖 4 條已選的邊 → Free 預覽 2 排、拖曳中不建，放開 → 8 個 quad、朝外、貼在表面、一個復原步驟、選取清掉；Ctrl+Z → 面拿掉、選取回來。拖到下面那塊的上緣 → Precise（接 4 條邊），放開 → 4 排 × 4 個 quad，兩邊的邊界都沒有多出點，下面那塊有 4 條邊變成內部邊。拖到只有 2 條直邊的小塊 → 「can't take」、維持 Free；Esc 取消、不建。Esc 清掉選取。中間挖 2×2 的洞 → Shift+雙擊：Follow Flow 停在洞的轉角（一邊 2 條），按面板的 Whole Border → 重選成整圈 8 條（按鈕不會多加點）、預覽 4 個 quad、Enter 填，只剩外框；16 段的圓洞 → 32 個 quad 貼在球面上；15 段 → 奇數、不填 |
| 面模式 bridge、填洞（圓柱、球面） | 兩次切片長出的兩圈（各 31 段）之間畫一條線 → bridge 預覽 31 × 12 個 quad，Enter 建，只剩兩圈外緣、沒有非流形、貼在圓柱上，導引線用掉，Ctrl+Z 還原；31 vs 27 段 → 中間轉接、全是 quad；31 vs 30 → 紅線、狀態列寫「odd difference」、Enter 不建。點模式雙擊選上面那圈的下緣（31 條）拖到下面那圈 → Precise 整圈，放開接成管子。球面上一圈面圍出的扁洞：點洞裡 → 填洞預覽，再點 → 取消；畫一圈圈起來 → 也標起來、不留導引線；Enter → 只剩外框、全是 quad；Ctrl+Z 洞和標記都回來；點網格外面不會標；存檔再讀回標記還在 |
| Retopo Mode（介面） | 註冊、反註冊、再註冊都不動 Blender 的標題列（`VIEW3D_HT_header.draw` 還是 Blender 自己的），沒有模式選單、模式 enum 留下來；側邊欄第一個是 Retopo Mode 開關，Source 欄位在 Point / Face 下面，等待中欄位變紅、提示從 Outliner 拖進來；欄位只收 mesh、不收 retopo 物件，放進 retopo 物件會換成它的高模；新的 retopo 物件放進綠色的 Paintopo collection（被拿掉會再掛回場景），再進來沿用同一個物件 |
| 切到別的模式就離開 | 工具執行中 context 變成 Edit / Sculpt / Vertex Paint → 工具結束、離開 Retopo Mode；Object Mode 照常執行 |
| Maya 雙擊選取、吸附（球面） | 7×3 的一塊：Shift+點第 2 條、Shift+雙擊第 5 條 → 中間 4 條；再雙擊第 6 條 → 接著選到 5 條；雙擊已選的第 3 條 → 取消回到 1 條；單獨雙擊一條 → Follow Flow 選下緣一整排 6 條（停在轉角）、狀態列有數量和走法；面板按 Whole Border → 重選成整圈 18 條（按鈕不會多加點）；這圈是外框 → 不預覽填洞、Enter 不建；切回 Follow Flow → 6 條、記住選擇。跨過轉角雙擊：Follow Flow 選那一邊的整排、Whole Border 選繞過轉角的那段；自己又點過之後換走法只影響下一次；沒有選取時沒有面板。Shift+雙擊的規則：Shift 點 a、Shift 雙擊 d → abcd；單獨雙擊 → 一整條；再雙擊同一條 → 整條取消；兩條線都選起來後雙擊第一條上已選的邊 → 只取消那一條線；雙擊 b 選整條、再雙擊已選的 d → 取消 b～d；不按 Shift 點選著的邊（不會移動）、點空白表面（照樣加點，Ctrl+Z 點和選取一起回來）、點面、點模型外 → 全部取消；不按 Shift 拖選著的邊 → 一起移動、選取還在；Shift 點一條只切換那一條；按選取按鈕不會取消選取。拖點：離得遠跟著游標、靠近吸過去（完全重疊）、1.25 倍還吸著、2 倍放開；吸住時放開 → 合併，沒吸住 → 不合併 |
| 刀子、面模式切片 / 刪除 / 刪節點、按鍵表（球面） | 點模式右鍵兩下橫切 4×4 → 預覽 4 刀、還沒切，Enter → 4 個 quad 變 8 個、沒有非流形，Ctrl+Z 還原；右鍵拖一條線 = 兩點；Esc 取消；刀線停在面中間 → 只切經過的面、不留懸空的點；角到角經過格點 → 切成 8 個三角形、沒有新點；斜切不經過格點 → 6 刀、7 個切點都在線上（最多偏 0.02px）；擦過格點 → 經過那 3 個點、沒有多出來的點。面模式：右鍵 = 刀子、Enter 切；Alt+左鍵切片（滾輪變密、放開長一圈、Esc 取消）；Ctrl+Shift 拖過 2 個面 → 放開才刪、Ctrl+Z 還原；Ctrl+右鍵刪接兩條線的節點 → 接成一條、Ctrl+Z 還原，T 字的節點 → 三條一起刪。偏好設定的按鍵表有 Tab、Point mode、Face mode，滑鼠的動作才有 Drag 按鈕 |
| 改按鍵、移動邊 / 面、提示面板、背面剔除（球面） | 預設按鍵不變；刀子改 K、切片改 Shift+Alt 拖曳、Point 的 Shift 改 Alt（停著就預覽補面）、離開改 Q、取消改 X、右鍵點 = 刀子 / 右鍵拖 = 切片、Alt+滾輪改筆刷，都照新的按鍵動作，舊的按鍵不再作用；重複的按鍵標出來；還原一個 / 全部。雙擊判斷：三連擊不會變成兩次雙擊。不按 Shift 點、雙擊邊界的邊 → 選取不變、不移動、不加點；Shift+雙擊 → 一整圈 6 條，按 Whole Border → 18 條；按鈕在最後選的邊旁邊，改過按鍵照樣按得到。拖邊 / 拖面 → 那幾個點一起移動、一個復原步驟；點一下面什麼都不變；Shift 選好上緣 6 條後拖其中一條 → 7 個點一起移動；邊拖到別條邊上 → 兩個點合併。提示面板：拖把手移動、不會拖出視窗、雙擊回原位；拖縮放把手 → 140%（寬度變大、中心不動），Esc 還原，最多 200% / 最少 50%，雙擊回 100%。B 切換視窗的背面剔除和 retopo 材質。背面剔除開著：背對鏡頭的面和它的點停上去都不會亮、點下去在表面加一個點；正面的邊照樣選得到；關掉又選得到 |
| 面數統計、求解器容錯（平面） | 12×12 互相牽連的網格（舊版會丟 `SVD did not converge` 的大小）0.13 秒解完、段數都是 ≥ 1 的整數，快取後再解 0.8 ms、結果一樣；NaN 矩陣、無限大 / NaN 的長度不會當掉；2×2 格的預覽統計 (306, 577, 272, 544) = 填完的網格；從既有網格的邊界往外長，預覽 (136, 264, 128, 256) = 實際多出來的（共用的邊界點不重複算）；Ctrl+滾輪上下，統計跟著變、再變回來；拖節點時統計跟著畫面上的區域；求解器丟例外時 refresh 不會丟出去、狀態列寫 `preview failed`、載入存起來的導引線（進 Retopo Mode）也沒事，下一次 refresh 就恢復 |
| 3 → 1 轉接（平面） | 填法本身：9 種段數組合（6/4、4/6、單排、10 對 4、左右那組、12 對 2、2 對 14…）都是一整片四邊形，邊界點數正確，內部點只接 3～5 條邊（沒有 2 條、沒有 6 條以上）；差奇數、單排放不下、兩組對邊都不同 → 做不到。面模式：上下兩條既有網格 6 對 4、4 對 6、左右 8 對 4、10 對 4、12 對 2 → 以前是紅色，現在填得起來、狀態列寫 `3-to-1 1`；填完全是四邊形、沒有非流形 / 沒焊 / 翻面，和兩條網格接成一塊；k 組轉接正好 2k 個接 3 條邊的點、接 5 條邊的點不超過 2k，預覽統計的面數 = 實際；6 對 3（奇數）、側邊只有 1 段的 12 對 2 還是紅色；6 對 6、上邊是自由導引線 → 照一般格子，不插轉接 |

### 有視窗的 Blender 5.2（自己另開一個，隔離的使用者資料夾，跑完自動關掉）

**1.2.0（裝好的 zip，視窗 2800×1600）**：標題列左上角是 Blender 原本的 `Object Mode ⌄`，開著 Retopo Mode 時也一樣；
側邊欄的 Retopo Mode 按鈕進入 → 工具執行；用 Blender 自己的模式切換進編輯模式 → 下一個事件工具就結束、離開 Retopo Mode；
再進入、按 Tab → 離開。

**1.1.0（裝好的 `paintopo-1.1.0.zip`，視窗 2800×1600、介面縮放 2，真的畫面截圖）**：

- 進入 Retopo Mode → 標題列是有外框的 `Retopo Mode ⌄` 下拉按鈕（Object / Edit Mode 時也一樣有外框）。
- 點模式 7×3 的一塊：Shift+點第 2 條、Shift+雙擊第 6 條 → 5 條，選取按鈕顯示 5、Follow Flow 亮；單獨雙擊一條 → 下緣整排 7 條；
  按 Whole Border → 整圈 20 條、`closed loop`，是外框所以不預覽填洞（修好：之前會把面填在原本的面上）；Esc 清掉選取、工具還在。
- 拖左下角的點到旁邊的點 → 黃圈 + `merge`，放開合併（33 → 32 點），Ctrl+Z 還原。
- 右鍵兩點斜切過整塊 → 預覽 6 刀，Enter → 21 → 27 面，切口沿著畫的線（修好：之前離頂點 5px 內就吸到頂點，切口變鋸齒）；狀態列 `knife cut 6 face(s)`。
- 面模式 Alt+左鍵 → 預覽一圈 42 面、大字面數，放開長出來；Ctrl+Shift 拖過 4 個面 → 紅色，放開刪掉。
- 右鍵、Esc 都不離開；Tab → 離開，標題列回到 Object Mode。
- Preferences > Add-ons > Paintopo 展開 → 按鍵表（General / Point mode / Face mode），只有滑鼠的動作有 Drag 按鈕（切片、Face 的 Ctrl 拖曳預設按下），Reset All Keys、Hint Panel Size、Reset Hint Panel。
- 上方面板換成鍵帽 / 滑鼠圖示；拖把手移到別處；縮放 70% / 130%，游標停在縮放把手上變綠。
- 點模式 Shift+雙擊 → 一整圈，按鈕出現在最後選的邊旁邊；Whole Border → 20 條。拖一條邊靠近別的點 → 兩個點吸過去合併（36 → 34 點）；拖一個面 → 四個點一起移動。
- Shift+雙擊的規則（走完整的 operator，按住 Shift 時夾著鍵盤自動重複的事件；一次是 Blender 標的雙擊、一次是自己用時間判斷的雙擊）：
  Shift 點 a、Shift 雙擊 d → abcd；不按 Shift 點空白處 → 全部取消；單獨 Shift 雙擊 b → 整條 7 條；再 Shift 雙擊已選的 d → 剩 a 和 efg；
  Shift 雙擊已選的 f → 整條取消；同一條雙擊兩次 → 選起來再取消；不按 Shift 點選著的邊、點模型外 → 全部取消；不按 Shift 拖選著的邊 → 一起移動、選取還在。
- 側邊欄的 Backface Culling 按鈕：關 / 開差 5 萬多個像素（背面變線框）。薄的模型（像耳朵）背面的大面：關著時游標停上去會亮；開著時不亮，點下去在正面加點。
- 側邊欄的面數統計（球面，面模式 3×3 條導引線 → 4 個區域）：Mesh 全是 0、After fill (preview) 81 / 144 / 64 / 128；Ctrl+滾輪加密 → 121 / 220 / 100 / 200（+121…）；Enter → Mesh 正好變成 121 / 220 / 100 / 200，下面顯示 No preview to fill；切到點模式只剩 Mesh。
- 3 → 1 轉接（球面）：上下兩條既有網格 6 段 / 4 段，左右各畫一條導引線 → 預覽填得起來（以前紅色），狀態列 `3-to-1 1`，轉接在正中間；Enter → 10 → 43 面全是四邊形，接成一整塊，內部 2 個接 3 條邊、2 個接 5 條邊的點，其他都是 4 條。

以下是之前版本的紀錄（當時 Tab 是 Free / Precise 切換、Esc / 右鍵會離開工具）：

視窗 1900×1050、介面縮放 1.5，用猴頭跑兩種模式（離屏繪製截圖）：

- 面板放在標題列和工具設定列下面、左邊工具列右側（實際量到的範圍：左 127、上 751，3D 視窗 1554×867）。
- Shift 停在額頭下緣的邊上 → 邊變黃色；邊下方 40px 的空白處 → 筆刷（不會憑空長面）。
- 從那條邊拉到鼻樑 → 10 格；拖終點、拉把手後 12 格，沿曲線排得整齊；Enter 定案。
- 從額頭下緣另一條邊拉到鼻樑那條面的側邊 → 邊變黃色、綠色預覽接上；放開後接起來（10 格）；
  拖起點時畫出軟選取的圈，額頭的網格跟著過渡。
- Ctrl+Shift 拖過額頭 3 個面中心 → 標記 5 個面（路徑經過的），放開前一個都沒刪，放開後刪掉，只剩刻意點的 4 個點。
- 拉完一條面 → 終點旁邊出現 Free | Precise（Precise 亮）；Tab → Free（看到拉的時候那條有點抖的原樣），再 Tab → 回到曲線。
- Alt+左鍵從額頭往下直直畫過網格 → 預覽 2 圈、78 個面（頭一段到開口、線尾經過的眼球一小段），放開 → 130 → 208 面、全是 quad，額頭的網格沒被切，工具還在。
  另外在猴頭上三個位置各切一刀檢查：沒有翻面或太斜的面，兩側的點離切口最多 1.14 倍半個 quad。

另外用 Blender 真的事件流程（`--enable-event-simulate`，事件從視窗進來、經過 Blender 的按鍵處理才到工具）跑一次：
網格外 40px / 6px 按 Shift → 都鎖黃色（6px 這次修好）；面上 6px 按 → 邊亮；拉一條面放開 → Precise，Tab / 點 Free 按鈕 → 回到放開前（頂點、面數一樣），再 Tab → 一樣的 Precise；
Alt+左鍵直直畫過額頭的網格和剛拉的那條面 → 預覽 1 圈、96 個面，放開 → 38 → 134 面；真的 Ctrl+Z → 回到 38；
後腦勺加一塊網格（從正面看被擋住、視線穿過去會打到它）→ 正面沒有網格的地方按 Shift：點模式、面模式都鎖黃色，移到額頭網格上還是黃色。
- 面模式：從額頭右下的網格邊界畫出一塊；游標停在下緣導引線上出現白點，點一下加一個節點；不按 Ctrl 停在黃點上不會亮、按 Ctrl 會亮，Ctrl+拖那個黃點往下 30px（移動 0.043）；
  網格上按 Shift 是白圈、網格外按 Shift 是黃圈（移到網格上還是黃色），沿額頭下緣刷過去，貼在邊上的 3 個節點都跟著頂點；
  刷到一半放開 Shift 再按 Esc → 網格完全還原、工具還在；填不起來的區域整塊紅色；Enter → 多 10 個面。
- 面模式右鍵（離屏截圖）：游標停在一條導引線上 → 那段亮起來、狀態列 `RMB: delete this segment`，說明多一行 `RMB on a guide`；右鍵 → 5 → 4 條，工具還在，兩端的節點一起拿掉；Backspace 還原。
- 面模式右鍵（真的事件）：畫 4 條線 → 1 個區域；停在下緣 → 亮起來；右鍵 → 剩 3 條、工具還在；畫線到一半右鍵 → 那條線取消、工具還在；不在線上的右鍵 → 離開工具。
- Retopo Mode（圓柱，視窗裡跑）：什麼都沒選按側邊欄的 Retopo Mode → 進入等待、工具還沒開，標題列模式選單顯示 Retopo Mode；
  Source 欄位放進圓柱 → 自動開始（面模式），`Pillar_retopo` 建在綠色（COLOR_04）的 Paintopo collection 裡、掛在場景底下；
  點模式 Alt+左鍵切一圈 → 游標旁大字 31 faces；再切一圈（滾輪調稀 → 23）；Shift+雙擊上面那圈的下緣 → 選 31 條；
  拖到一半 → Free 綠色預覽 155 面；拖到下面那圈 → Precise 藍色預覽 359 面（31 → 23 中間轉接）；Esc → 取消、選取還在，再 Esc → 清掉選取、工具還在；
  面模式在兩圈之間畫一條線 → bridge 預覽（和一般區域一樣的格線），Enter → 54 → 390 面；從標題列模式選單選 Object Mode → 離開，選單變回 Object Mode；
  選著圓柱按 Retopo Mode → 直接開始、欄位填好，再按一次 → 離開。整個過程視窗真的重畫標題列沒有錯誤訊息。

### 1.2.1 → 1.2.2

- 側邊欄（N > Paintopo）最下面多一個 **Video Tutorial** 按鈕，用瀏覽器開 YouTube 上的教學影片
  （六分鐘，英文旁白和字幕）。用的是 Blender 內建的開網址功能，外掛本身不連網路。其他功能和操作都沒有變。

### 1.2.0 → 1.2.1

- Blender Extensions 審核要求：**模組的匯入改成官方的寫法**（Add-on Development Setup > Reloading Scripts）。
  `__init__.py` 第一次載入時用相對匯入把 16 個子模組全部匯入，Reload Scripts 時用 `importlib.reload` 逐一重新載入
  （順序照相依關係）；所有 import 都移到檔案開頭，函式裡不再有 import。功能和操作都沒有變。
- 工具執行中開新檔、開別的檔或關 Blender：現在會照常收尾（拿掉繪製 handler、釋放 BMesh）。
  以前這兩個繪製 handler 會留到 Blender 關掉為止，關 Blender 時主控台還會出現 `Not freed memory blocks`。
- 停用外掛時把排了還沒執行的計時器一起取消；側邊欄一行提示文字結尾的句點拿掉。
- 程式裡的註解和 docstring 全部從繁體中文改成英文，方便審核人員和其他開發者閱讀；程式碼本身沒有任何更動。

### 1.1.0 → 1.2.0

- 為了上架 Blender Extensions 平台：**拿掉 3D 視窗左上角模式選單裡的 Retopo Mode**（以前是把 Blender 的標題列換掉），
  只留側邊欄的開關、Point / Face 按鈕和 F3。用 Blender 自己的模式選單或 Ctrl+Tab 切到別的模式時，會自動離開 Retopo Mode。
- `blender_manifest.toml` 補上 website、copyright，maintainer 改成 IMTDGo；拿掉舊式的 `bl_info`。

### 1.0.0 → 1.1.0

- **Retopo Mode**：側邊欄最上面多一個 Retopo Mode 開關，3D 視窗左上角的模式選單也多一個 Retopo Mode（開著時選單顯示 Retopo Mode）；
  Point / Face 按鈕下面多一個 Source 欄位：進入時選著 mesh 就直接用它，沒選就在欄位裡挑或從 Outliner 拖進來。
  新建的 retopo 物件一律放進綠色的 Paintopo collection。
- 標題列的模式選單是有外框的下拉按鈕（和 Blender 原本的一樣）。
- **Tab 離開 Retopo Mode**；Esc、右鍵都不會離開（Esc 取消、右鍵是刀子）。Free / Precise 只用按鈕切換。
- 點模式 Shift 選邊界的邊：點一下加選 / 取消；**Shift+雙擊像 Maya**：選一段、取消一段、單獨雙擊選 / 取消一整條；
  最後選的邊旁邊顯示已選幾條，兩種走法 **Follow Flow**（照佈線、轉角停）/ **Whole Border**（所有連著的邊界）。
  **只有按住 Shift 才會選取**；不按 Shift 點一下任何地方 = 取消全部選取。
  選 2 條以上一起擠出，拖到別條邊界附近時檢查邊夠不夠，夠就從 Free 預覽變成 Precise 預覽（接上去的結果），放開左鍵才建。
- 點模式拖點靠近別的點會吸過去（黃圈 + merge），放開合併；**邊、面也可以拖**，和拖點一樣（選起來的邊一起移動）。
- **背面剔除**：側邊欄按鈕或 B 鍵；開著時背對鏡頭的面只剩線框，而且選不到（點下去在正面加點）。
- **上方面板**改成鍵帽 / 滑鼠圖示，可以拖到別處、拖右下角縮放；側邊欄不再列按鍵。
- **按鍵可以改**：偏好設定裡每個按鍵都能換（含滑鼠鍵、Drag 開關），衝突會標出來，上方面板跟著顯示新的按鍵。
- **刀子**（兩種模式）：右鍵加點、右鍵拖一條直線，Enter 沿線切開網格。
- 面模式也有 Alt+左鍵視角切片、Ctrl+Shift+左鍵刪點 / 邊 / 面，Ctrl+右鍵刪節點（接兩條線的節點刪掉後兩條接成一條）。
- 點模式選一整圈封閉的邊按 Enter 填洞（選的是外框就不填）；面模式在洞裡點一下（或畫一圈圈起來）填洞。填法照洞的形狀選，貼著高模的曲率。
- 面模式在兩圈封閉的邊界（例如兩次視角切片的結果）之間畫一條導引線，直接預覽 bridge，Enter 建。
- 視角切片拖曳中，游標旁邊用大大的數字顯示這圈有幾個面。
- 側邊欄的**面數統計**（頂點、邊、面、三角面），面模式另外顯示填下去之後的數字。
- 面模式的**3 → 1 轉接**：四邊形對邊被既有網格固定成不同段數（差偶數）時不再變紅，中間插轉接填起來。
- 修正：同一個網格做到後面，面模式一直加面會越來越卡，最後出現 `SVD did not converge` 被強制退出 Retopo Mode，
  而且再也進不去。段數求解改成分群、快取、不用會失敗的 SVD；求解出錯也不會關掉工具。
  （83 個區域的磚牆導引線：每畫一筆從 1.5 秒變 0.2 秒，沒動到時重算從 1.15 秒變 9 ms，填出來的結果完全一樣。）

### 0.3.0 → 1.0.0

- 面模式有時候有區域沒填：貼在網格邊上的三角形區域，求段數時沒有考慮「每段至少 1」，取整時才被夾回去，等式就斷了；
  共用邊的旁邊區域也會一起被拖累。改成求解時就守住下限；真的解不出來的區域改當四邊形，或先拿掉它再解其他的。
- 點模式憑空長面改成：Shift 停在邊界的邊上、邊亮起來，才能從那條邊拉出去。
- 拖曳到一半（拉長面、拖節點、拖曲線、標記刪除）按 Esc / 右鍵只取消那次拖曳，不會離開工具。
- 拉長面時拉到別條邊界的邊上就接上；接上後兩端用曲線編輯，起點 / 終點可以拖（軟選取帶動周圍網格）。
- 平滑分成白色（網格上，邊界不動）和黃色（網格外，連邊界）；在網格外按下 Shift 就鎖定黃色平滑，放開 Shift 才解除。
- 面模式也可以 Shift 平滑（白 / 黃，同上）；Shift+滾輪改筆刷大小（點模式也可以），兩種模式共用。
- 面模式左鍵點一下導引線就加一個節點，不用再畫一小段；黃點照舊按住 Ctrl 才能拖。
- 點模式加了 Alt+左鍵拖曳的視角切片（取代原本 Ctrl+Shift+右鍵的圓形切割）。後來改成不切既有的網格，
  直接在高模上下刀的地方長一圈面（一排 quad），好幾個獨立的部分各自一圈；以前線底下沒有網格就什麼都不做。
- 點模式拉完一條面後跳出 Free / Precise 切換（Tab 或點按鈕）：Free 保留放開前拉出來的樣子，Precise 是曲線編輯（預設）。
- 黃色平滑在網格外按下 Shift 那一刻就鎖定，就算按在邊界的邊外面幾 px（以前離邊 11px 內會先亮邊、不鎖定）。
- 黃色鎖定：網格繞到模型背面時，視線穿過高模會打到背面的面，被當成「在網格上」→ 白色、不鎖定。
  改成只算看得到的面（兩種模式、補面預覽、Ctrl+Shift 選面都用同一個判斷）；按住 Shift 時鍵盤自動重複的按下事件也不會重新判斷。
- Ctrl+Shift 沿著一圈邊拖過去標記時，經過頂點（幾條邊交會）偶爾會多標到交叉的那條邊，刪掉後多合併一格；
  改成拖曳中只在邊的中段才標（測試重跑 10 次都對，以前大約 3 / 10 會錯）。
- 面模式填不起來的區域整塊鋪紅色，紅框畫在導引線上面。
- Ctrl+Shift 在很短的邊中間（例如很密的一圈邊）會選到點；點的拾取半徑改成最多到邊長的 30%。
- 黃色平滑也會順沒有面的邊，以前只順有一邊有面的邊界。
- 面模式加了右鍵刪除導引線段（游標停在線上那段會亮起來）。順便修了：面模式畫線、平滑到一半按 Esc / 右鍵，以前會直接離開工具，現在只取消那一下。

### 0.2.2 → 0.3.0

- 拿掉線模式；點模式從邊界憑空長面，拖曳時鎖定同一條邊，放開後用曲線編輯，結束後曲線消失。
- Ctrl+Shift 可以刪點、邊、面，先標記、放開才刪，可拖曳連續標記；刪掉後不留孤立點。
- 平滑筆刷在網格外按下時連邊界一起平滑。
- 上方面板重做：不再寫進 Blender 標題列（原本會和面板疊在一起），避開標題列 / 工具列 / 側邊欄，分頁下方列出按鍵說明。
- 側邊欄拿掉 Quad Size、Relax Iterations（密度用 Ctrl+滾輪調），改列出目前模式的按鍵。
- 修正：面在螢幕上很小時，邊界旁的預覽會對到同一條邊界上的鄰點，摺出歪掉的面。

## 已知限制

- 沒有對稱、Edge Flow、Circle Loop。
- 刀子只切 retopo 網格、只切看得到的面，不切高模。
- 面模式的區域如果橫越很深的凹槽（例如猴頭眉心），凹槽旁那一格會被拉扯；沿凹槽畫邊界比較好。
- Retopo Mode 不是 Blender 真的物件模式（外掛沒辦法新增），只在側邊欄切換；左上角的模式選單照樣顯示 Object Mode。
- Bridge、填洞、選一整圈擠出接到另一圈：兩邊段數差奇數時沒辦法全用 quad，不會建。
- 刪掉兩側都有面的單一條邊會變成六邊形（Maya 的刪邊也是這樣）；要回到四邊形就把整圈 loop 都標起來。
- 視窗小、介面縮放大時，上方面板會蓋到模型上緣；可以把它拖開、縮小，或點目前的分頁收起說明。

## 授權

GPL-3.0-or-later，全文見 [LICENSE](LICENSE)（和 `paintopo/blender_manifest.toml` 的 `license` 一致）。

---

## English

[中文](#paintopo) | **English**

Paintopo is a retopology extension for **Blender 5.2 and later** (tested on 5.2 and 5.3): you draw the new topology straight onto the high-poly model.
Current version **1.2.2**, released as a Blender extension (`blender_manifest.toml`). License: GPL-3.0-or-later.

Two modes, both inside **Retopo Mode**:

- **Point** – Maya Quad Draw style. Click points, Shift fills quads, grow a strip out of a border edge and bend it like a
  Bezier curve, Shift-select border edges (Maya-style double-click, two walk modes) to extrude them, join them to another
  border or fill a hole. Dragging a point, edge or face moves it; dropped onto another point it snaps and merges.
- **Face** – draw guide lines and every closed region fills with quads. A guide between two rings bridges them;
  click inside a hole to fill it.
- Both modes: Alt+LMB view slice (a ring of quads round the model), RMB **knife** (Enter cuts), Ctrl+Shift mark-and-delete,
  B toggles **backface culling** (faces seen from behind become wireframe and can't be picked).

### Tutorial video

[![Paintopo video tutorial on YouTube](docs/tutorial-video.jpg)](https://youtu.be/k-Qcj2KVfnY)

**[Watch the full tutorial on YouTube (6 minutes)](https://youtu.be/k-Qcj2KVfnY)**: installing the extension, then
every tool in order, with English narration and captions and the keys for each step listed beside the viewport.
In Blender, the **Video Tutorial** button at the bottom of the sidebar (N > Paintopo) opens the same video.

A shorter run-through without narration, under three minutes, with the keys being pressed shown live at the bottom-left:

https://github.com/user-attachments/assets/306a5a6b-322d-4335-b474-36623a7e30f9

### Install (Blender 5.2 and later)

Download `paintopo-1.2.2.zip` from [Releases](https://github.com/IMTDGo/Paintopo/releases) and drag it into Blender, or use
Edit > Preferences > Get Extensions > ⌄ (top right) > **Install from Disk…**.
Installing over an older version replaces it; no restart is needed.

To build the zip yourself, run this from the repo root (it validates the manifest and skips `__pycache__`):

```powershell
& "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" --factory-startup --command extension build --source-dir paintopo --output-dir .
```

### Retopo Mode

1. Select the high-poly mesh (or an existing `<name>_retopo` object) and press **Retopo Mode** at the top of the sidebar
   (N > Paintopo). The **Point / Face** buttons enter in that mode; F3 "Retopo Mode" works too.
2. With no mesh selected, Retopo Mode waits and the **Source** field turns red: pick the mesh there or drag it in from
   the Outliner. Changing the Source while the tool runs saves the guides and restarts on the new object.
3. While it runs, the sidebar's Retopo Mode button stays pressed. Leave with **Tab** or the sidebar toggle; switching to
   Edit / Sculpt… with Blender's own mode menu (or Ctrl+Tab) leaves it too. **Esc and right-click never leave** (Esc
   cancels, right-click is the knife).
4. New retopo objects (`<name>_retopo`) go into the green **Paintopo** collection.
5. The viewport gets a colored frame (Point green, Face blue) and a panel at the top with the mode tabs, the status line
   and the keys for the current mode, drawn as key caps and mouse icons (`hold` = hold the key, dashed arrow = drag,
   `×2` = double-click). Click the current tab to hide / show the keys. **Drag the ⠿ grip** next to PAINTOPO to move
   the panel (double-click it to put it back) and **drag the corner handle** to resize it (50–200 %, double-click = 100 %).
6. The sidebar has a **Backface Culling** button (same as B). While it's on, faces seen from behind are drawn as
   wireframe and **can't be picked**: hovering them highlights nothing and a click adds a point on the front instead.
7. The sidebar shows **mesh stats**: vertices, edges, faces and triangles of the retopo mesh. In Face mode with a preview
   it adds **After fill (preview)**: the totals after Enter and how many get added (shared borders and points welded to
   the existing mesh count once). It updates right away on Ctrl+Wheel, new guides and deletes.
8. The **Video Tutorial** button at the bottom of the sidebar opens the [tutorial](https://youtu.be/k-Qcj2KVfnY) on
   YouTube in your web browser.

Your mesh and unbuilt guides carry over the next time you enter, so you can keep drawing from the old borders.

**Every key can be changed** in **Edit > Preferences > Add-ons > Paintopo** (expand the entry): click a key button and press
the new key or mouse button (with Ctrl / Shift / Alt if you like). Mouse actions have a **Drag** toggle (on = it only
counts when you hold and move, like the slice). Clashing keys are flagged (`Same key as: …`); the arrow on each row resets
it and Reset All Keys resets everything. The hint panel always shows the keys set there. The same page has Hint Panel Size
and Reset Hint Panel.

### Common keys

| Input | Action |
|---|---|
| 1 / 2, or click a tab | Point / Face mode |
| Tab | **Leave Retopo Mode** (afterwards Blender's Ctrl+Z undoes the whole session in one step) |
| B | **Backface culling** on / off (also a sidebar button): back faces turn wireframe and can't be picked, snapped to or smoothed |
| Enter | Cut along the knife if it has points; otherwise Face: build every closed region, Point: finish the strip being edited / fill the selected hole |
| Ctrl+Z / Backspace | Undo inside the tool (64 steps) |
| Esc | Cancel: the knife points first, then the Point-mode selection; in the middle of a drag it cancels that drag. **Never leaves** |
| RMB / RMB drag | **Knife** (see below). In the middle of a drag RMB cancels it; in Face mode RMB on a guide deletes that segment. **Never leaves** |
| Alt+LMB drag | View slice (both modes) |
| Ctrl+Shift+LMB | Mark points / edges / faces, release = delete (both modes) |
| Ctrl+Wheel | Face: density; Point: brush size (strip density while a strip curve is being edited) |
| Shift+Wheel | Smooth brush size (shared by both modes) |
| Wheel, MMB, Alt+MMB / Alt+RMB | Navigate the view as usual (the Maya keymap works, except Alt+LMB, which is the slice) |
| Sidebar, toolbar, navigation gizmo | Still clickable while the tool runs |

### Point mode (Maya Quad Draw style)

| Input | Action |
|---|---|
| LMB on the surface | Add a point |
| LMB drag a vertex, edge or face | Move it along the surface (the edge / face under the cursor lights up first). Near another vertex it **snaps** onto it (yellow ring + `merge`; it lets go at 1.5× the distance, so it doesn't jitter). Release while snapped = merge |
| Shift between points | Green quad preview; Shift+LMB builds it, drag to keep filling |
| Shift on a border edge, then drag | The edge turns yellow; drag out to grow a strip along it. On release, **Free / Precise** buttons appear (Precise = an editable curve, the default). Drag onto another border edge to join it |
| Shift on a face | **White smooth**: the border stays put |
| Shift pressed off the mesh | **Yellow smooth**: the border is smoothed too; locked until Shift is released |
| Shift+click a border edge | Select / deselect it (orange). **Only Shift selects. A plain click (no Shift, no drag) anywhere clears the whole selection**: on an edge, a face, empty surface or off the model (on the surface it still adds a point; Ctrl+Z brings both back) |
| LMB drag a selected edge (no Shift) | Moves every selected edge together, snapping and merging like a point; the selection stays |
| Shift+double-click a border edge | Like Maya. The start is the last edge you Shift-clicked or double-clicked that is **still selected**. On an **unselected** edge: with a start, select the span from it (keep double-clicking to extend); without one, select the whole line. On a **selected** edge: with a start, deselect the span back to it; without one, deselect that whole line (so double-clicking the same edge twice selects, then deselects it). A start on a different line counts as no start |
| Selection buttons (next to the last selected edge) | Show how many edges are selected (`closed loop` when they form one) and switches the walk: **Follow Flow** follows the quads and stops at corners (Maya edge loop); **Whole Border** walks every connected border edge, for messy topology. Switching right after a double-click redoes it with the new walk; the choice is remembered |
| Shift+drag selected edges | Extrude them together; near another border with enough edges it turns into a Precise join. A whole ring dragged onto another ring makes a tube |
| Enter with a closed loop selected | Fill the hole, following the surface curvature. A patch's outer border is not a hole and is not filled; odd edge counts can't be all quads |
| Ctrl on an edge | Preview / insert an edge loop |
| Ctrl+Shift | Mark what's under the cursor (point > edge > face), drag to mark more, release LMB = delete |
| Alt+LMB drag | View slice |
| RMB / RMB drag | Knife |

Strip curve (Precise): drag the yellow ends (soft selection carries the mesh around them), the white handles bend it,
Ctrl+Wheel sets its density. Clicking elsewhere, Enter, switching mode or leaving finalizes it; Ctrl+Z goes back to
before the drag. **Free** keeps the strip exactly as you drew it.

### Face mode (closed regions fill themselves)

| Input | Action |
|---|---|
| LMB drag | Draw a guide (overshoots are trimmed, near-misses snap within 28 px, crossings split) |
| Click a guide | Add a node there |
| Ctrl+drag a yellow node | Move it; drop it on a node to merge |
| Ctrl+RMB on a node | Delete the node: two guides through it become one, three or more go with it |
| RMB on a guide | Delete that segment |
| RMB elsewhere | Knife |
| Guide between two closed rings | Bridge preview (e.g. between two slices) |
| Click inside a hole, or circle it | Fill-hole preview |
| Alt+LMB drag | View slice, same as Point mode |
| Ctrl+Shift+LMB | Mark mesh points / edges / faces (red), drag to mark more, release = delete |
| Shift | White / yellow smooth, as in Point mode |
| Ctrl+Wheel | Density |
| Enter | Knife cut if it has points, otherwise build every closed region |

Regions fill by corner count: 4 → a grid; 3 and 5–8 → N quads around a center; 2 → split in two; 1 → teardrop;
0 (round) → a ring of quads plus a grid. All segment counts are solved together so shared edges match and edges on the
existing mesh keep their counts. A region that can't be filled turns red. Groups of regions that share no edge are
solved separately and cached, so lots of guides (or a red region) don't slow down every stroke. When a
4-corner region's opposite sides are pinned to different counts (e.g. existing mesh borders with 6 and 4 edges), it
fills with **3-to-1 transitions** in the middle rows instead of turning red (an even difference only; spread over several
rows when it's large, never two side by side; the status line says `3-to-1 N`). Regions that already match are untouched. If the solver fails, that
preview is skipped and the status line says `preview failed`; the tool keeps running and can be entered again.

### View slice (Alt+LMB drag)

Draw a line: the plane through it along the view direction cuts the **high-poly** model, and a ring of square quads
grows along the cut, all the way round the back. Every separate part the line crosses (pillars, eyeballs) gets its own
ring. The existing retopo mesh is not cut. While dragging, a big number shows the face count and the wheel changes the
quad size. Release builds, Esc cancels.

### Knife (RMB, both modes)

- RMB click adds a knife point; RMB drag adds a straight line (two points). Points stick to nearby retopo vertices and
  to the high-poly surface; a faint line from the last point to the cursor shows the next cut.
- Pink shows where it will cut; the status line shows the point and cut counts.
- **Enter cuts** the visible faces along the line (new points are projected onto the high-poly) as one undo step;
  Esc cancels.
- A line passing within ~4 px of a vertex goes through it (no slivers); a line that ends inside a face leaves no
  dangling points.

### Known limitations

- No symmetry, Edge Flow or Circle Loop.
- Retopo Mode isn't a real Blender object mode (add-ons can't add one); it lives in the sidebar and Blender's mode menu
  keeps showing Object Mode.
- Bridges, hole fills and ring-to-ring joins need an even difference in edge counts to stay all quads.
- The knife cuts the retopo mesh only, and only the faces you can see.
- Deleting a single edge between two faces leaves a hexagon (as in Maya); mark the whole loop to remove a loop.
- In a small window with a large UI scale the top panel covers the model; drag it away, shrink it, or click the current
  tab to hide the keys.

### Tests

22 background suites (545 checks, simulated input in Blender 5.2) pass, plus a run of the installed zip in a real
Blender window with screenshots. The detailed logs are in the Chinese section (測試結果).

### Changes in 1.2.2

- The sidebar (N > Paintopo) has a **Video Tutorial** button at the bottom. It opens the tutorial on YouTube (six
  minutes, English narration and captions) in your web browser, using Blender's own "open URL" operator; the add-on
  itself does not go online. Nothing else changes.

### Changes in 1.2.1

- Requested by the Blender Extensions review: **modules are imported the way the official guide asks for**
  (Add-on Development Setup > Reloading Scripts). `__init__.py` imports all 16 sub-modules with relative imports on
  first load and reloads each of them with `importlib.reload` on Reload Scripts, in dependency order; every import now
  sits at the top of its file, none inside a function. Nothing changes in how the tools work.
- Loading another file or quitting Blender while Retopo Mode is running now cleans up (draw handlers removed, BMesh
  freed). Before, the two draw handlers stayed registered until Blender closed.
- The pending start timer is cancelled when the add-on is disabled; one sidebar hint lost its trailing full stop.
- All code comments and docstrings are now in English (they were in Traditional Chinese), so reviewers and other
  developers can read them; no code changed for this.

### Changes in 1.2.0

- For the Blender Extensions platform: **Retopo Mode is no longer added to the viewport's mode menu** (that replaced
  Blender's header drawing). Use the sidebar toggle, the Point / Face buttons or F3. Switching to another mode with
  Blender's own mode menu or Ctrl+Tab leaves Retopo Mode.
- `blender_manifest.toml` gains website and copyright, maintainer is IMTDGo; the legacy `bl_info` is gone.

### Changes in 1.1.0

- **Retopo Mode**: a toggle at the top of the sidebar and an entry in the viewport's mode dropdown (a boxed dropdown,
  like Blender's own), a Source field, and a green Paintopo collection for new retopo objects.
- **Tab leaves Retopo Mode**; Esc and right-click no longer leave. Free / Precise switch with their buttons only.
- Maya-style Shift+double-click selection (span, unspan, whole line on / off) with **Follow Flow / Whole Border** buttons and the
  selected edge count next to the last selected edge. Only Shift selects; a plain click anywhere clears the selection.
- Extrude selected border edges together, join them to another border, or press Enter to fill a selected closed loop.
- Dragging a vertex, edge or face moves it; it snaps onto nearby vertices and merges on release.
- **Backface culling** (sidebar button or B): back faces turn wireframe and can't be picked.
- The hint panel uses key-cap and mouse icons, can be dragged and resized; the sidebar no longer lists keys.
- **Editable keys** in Preferences (keyboard or mouse, Drag toggle, clash warnings).
- **Knife** in both modes: RMB points / RMB-drag lines, Enter cuts.
- Face mode: Alt+LMB slice, Ctrl+Shift delete, Ctrl+RMB delete node, bridge between two rings, click-to-fill holes.
- A big face count next to the cursor while slicing.
- Mesh stats in the sidebar (vertices, edges, faces, triangles), plus the totals after filling in Face mode.
- Face mode **3-to-1 transitions**: a quad region whose opposite sides are pinned to different (even-difference) counts
  fills instead of turning red.
- Fix: on a growing mesh Face mode got slower with every new face until `SVD did not converge` threw you out of Retopo
  Mode, and entering again failed the same way. The count solver now splits the problem into independent groups, caches
  them and avoids the failing SVD; a solver error no longer stops the tool. (83-region brick guides: 1.5 s → 0.2 s per
  stroke, 1.15 s → 9 ms for an unchanged refresh, identical fills.)
