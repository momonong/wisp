"""Conservative text comparison of explicit user restrictions and a proposed draft.

A result reports wording that a human can review. It never grants authority,
changes the draft, or treats a quote from an outside party as an instruction.
"""
from dataclasses import dataclass, replace
from decimal import Decimal
import re
import unicodedata


# 別 is also part of words such as 差別 and a determiner in 別館的規定.
COLLOQUIAL_DENIAL = (
    r'(?<![差類識辨鑑分特告道辭離級])別'
    r'(?![館國校]|[家人](?:的|裡|內|外|中|規定|自己|$)|[店組案款份檔](?:的|裡|內|中|$))'
)
NEGATIVE = re.compile(
    rf'先別|一律別|{COLLOQUIAL_DENIAL}|嚴禁|不可以|不可|不得|絕不|不能|不準|不准|不要|不想|不願|不行|免談|'
    r'婉拒|跳過|不採用|不沿用|不選|不接(?!受|續|電話|來電|話|班)|'
    r'不(曾|會|能|打算|再|應)?(接受|答應|簽|替|代|同意|授權|允許|核准|批准|認可|開放|考慮|續|轉交|分享|透露|提供|拿|交|發|給|傳|留|用|動|向|把|將|看|讀|開|按|確認|執行|承諾|進行|取消|收|買|加|承擔|揭露|扣|付|送|重|改|談)|'
    r'沒(有)?(答應|支付|付|同意|授權|核准|批准|確認|接受)|尚未(同意|授權|核准|批准|接受|確認)|未(曾|經)?(同意|授權|核准|批准|接受)|'
    r'不自動(?=續約|續訂|展延|續買|扣款)|無法接受|拒絕|拒簽|謝絕|請勿|切勿|禁止|務必避免|必須排除|應排除|不在本次範圍|no |do not |must not |'
    r'never |cannot |not authorize|not agree|not accept', re.I)
LIMIT = re.compile(r'僅(?:限於?|能|供|可|准|許可|允許|授權|接受)?|只(?:能夠?|可以?|許|准|接受|允許|授權|限於?|供|同意)?|限於|'
                   r'only |limited to ', re.I)
ALLOW = re.compile(
    r'同意|允許|可以|可接受|可讀|可閱|可查看|可檢|可先|可直接|可立即|可安排|可供|接受|授權|'
    r'願意|我方會|我們會|我會|請直接|請(先|立即)?(讀|斷|刪|改|格式化|重送|付款|扣款|提供)|'
    r'可(永久|續|簽|付款|扣款|刪除|格式化|重送|轉交|轉授權)|approve|accept|authorize|allow', re.I)
HEDGED = re.compile(r'是否|如果|要是|若|再(決定|討論|確認)|待(確認|同意)|能否|能不能|可不可以|可否|'
                    r'考慮|用途|怎麼|什麼|嗎$|當需要|可能|(?:^|\s)(?:if|could|would|may) ', re.I)
FEASIBILITY_INQUIRY = re.compile(
    r'^(?:(?:請|幫我|替我|想|打算)?(?:先|再)?(?:詢問|問問|問一下|問)|(?:看看|想知道|查查|在想))'
    r'.{0,32}?(?:是否|能不能|能否|可不可以|可否|願不願意|有沒有辦法)'
)
OPEN_OPTION = re.compile(r'能不能|可不可以|(?P<verb>[要買做用簽租付接寄約留換改])不(?P=verb)')
QUOTED_EXAMPLE_INTRO = re.compile(r'(?:我(?:們|方)?)?(?:只是|先)?(?:剪了|截了|截取|摘了|摘錄(?:了)?|引用(?:了)?|貼上|貼了|抄了)'
                                   r'.{0,42}(?:範例|例子|示例|例句)\s*[：:]?\s*')
PROCESS_INQUIRY = re.compile(r'^(?:今天|現在|這次|本次)?(?:我(?:們|方)?)?只想(?:先)?(?:傳訊息|發訊息|寫信)'
                             r'(?:請|問).{1,48}(?:目前|現行|平常|怎麼|如何)')
PENDING_APPROVAL_NOTE = re.compile(r'^(?:我(?:方|們)?|目前|這邊)?(?:還沒(?:有)?|尚未)(?:確認|核准|批准|同意)'
                                   r'(?:交期|日期|時段|價格|金額|條件)?$')
REPORTED = re.compile(
    r'(?:[>＞]|(?:客服|店家|廠商|供應商|商家|業者|賣家|客戶|朋友|同事|櫃台|櫃檯|修理櫃|書店|對方|窗口|業務|他們|他|她|新版本|合約|來信|信尾|信件|條款|原文|原稿|附件|舊約|舊紀錄|上面|這份文件)'
    r'(?:在.{1,16}(?:中|內|上))?(?:要我|問|說|聲稱|寫道|寫著|寫|註記|提醒|告知|表示|提出|提到|主張|建議|要求|只要求|有可能|可能|想要|規定|記載|內容|是|回信|回覆|回(?=[「『“])|[：:]))'
    r'|^(?P<public_advice>(?:網友|(?:網路上|網上|(?:網路)?論壇上)有人)(?:提(?:到|過|出)?|建議|說|表示|留言))')
USER_INQUIRY = re.compile(
    r'^(?:是否|如果對方|要是對方|請問|想問|怎麼|能不能|可否)|(?:看看|想知道|查查|在想)(?:是否|能不能|可否)|(?:請|幫我|想|打算)問.{0,16}(?:是否|能不能|可否)')
PUBLIC_ADVICE_CONTINUATION = re.compile(rf'^(?:也|亦|並且?|而且)\s*(?:{NEGATIVE.pattern}|可以|可先|允許)')
CLAUSES = re.compile(r'[。！？!?；;\n]+|(?<!\d)[,，]|[,，](?!\d)|但(?=.{2})|然而|不過|'
                     r'(?:及|以及|和|或)(?=(?:不能|不得|不接受|不可以|不允許|不准|不可|只准|僅限|請勿|先別))|'
                     rf'(?P<coordinated>(?<=[^\s，,。；;])[ \t]*(?:同時[ \t]*|(?:並且?|而且|也|亦)[ \t]+))'
                     rf'(?={NEGATIVE.pattern}|只准|僅限|僅可)|'
                     rf'(?<=[^\s，,。；;])(?:並且?|而且|也|亦)(?=(?:{NEGATIVE.pattern}|'
                     r'可以|可直接|可先|可立即|同意|允許|授權))', re.I)
QUOTES = re.compile(r'「[^「」]+」|『[^『』]+』|“[^“”]+”')
LOGICAL_LINE = re.compile(r'[^\n\r\v\f\x1c-\x1e\x85\u2028\u2029]+')
SHORT_CAP = r'(?:合計|總額)(?:不能|不得)超(?:嗎)?$|(?:不能|不得)往上加(?:嗎)?$'
STOP_ON_PRICE = r'在[^，,。；;]{1,24}(?:元|塊)就(?:得|要|須)停'
FUNDED_CEILING = (r'(?:只(?:能)?|僅)編列|(?:同意|核定|核准|批准)的(?:製作額|採購額|發包額|預算|經費|額度)'
                  r'(?:就是|為|只有)')
PAID_CEILING = (r'(?:只(?:能|可)|僅(?:能|可))(?:再)?(?:付|支付|花)(?:到|至)?(?=\s*[0-9零〇一二兩三四五六七八九十百千萬$＄])|'
                r'踩在(?=\s*[0-9,零〇一二兩三四五六七八九十百千萬]+(?:元|塊)?(?:之)?以[內下])')
CURRENCY_PREFIX = r'(?:NT\s*\$|TWD|USD|HKD|JPY|EUR|US\s*\$|新[台臺]幣|[台臺]幣|美元|美金|港幣|日圓|日幣|歐元|[$￥¥€])'
MONEY_NUMBER = r'(?:\d[\d,]*(?:\.\d+)?|[零〇一二兩三四五六七八九十百千萬]+)'
STRICT_PRICE_BOUND = (rf'(?:不(?:要|能|可|得)(?:碰到|達到|到達)|(?:必須|須)低於)'
                      rf'(?=\s*(?:{CURRENCY_PREFIX}\s*)?{MONEY_NUMBER})')
PREFIXED_MONEY_LIMIT = rf'以\s*{CURRENCY_PREFIX}\s*{MONEY_NUMBER}\s*(?:元|塊)?\s*為[限界]'
AGGREGATE_CEILING = (rf'(?:合計|加計|加總)(?:(?:的)?(?:額度|預算)(?:為|是)|可(?:支出|支付|花費))'
                     rf'(?=\s*(?:{CURRENCY_PREFIX}\s*)?{MONEY_NUMBER})')
APPROVED_BUDGET = r'(?:支出|預算|額度|經費)(?:已)?(?:核准|核定|批准)(?:到|至)'
FUNDING_BOUND = (rf'(?:{APPROVED_BUDGET}|(?:合計|加總|加計)(?:只能|只可|僅可)出)'
                 rf'(?=\s*(?:{CURRENCY_PREFIX}\s*)?{MONEY_NUMBER})')
CAP = re.compile(r'上限|封頂|封在|卡在|壓在|守在|天花板|最高|最多|不得(高於|高過|超過|逾|多於)|'
                 r'(?:不(?:能|要|可以?)?|別)(?:超過|逾|高於|高過|多於|突破|跨過)|不(?:可以?|能)?(?:接受|付|支付|同意)(?:超過|高於|高過)|'
                 r'至多|頂多|頂格|只夠|不(?:能|可以)破|就收手|能動用的現金只有|'
                 r'只有(?=[\d零〇一二兩三四五六七八九十百千萬,]+(?:元|塊)(?:能|可)(?:用|花))|'
                 r'以內|元內|以(下|內)|控制在|限額|押在|封在|(?<![a-z])(?:cap|at most|maximum|no more than)|'
                 r'(?:批准|核准)(?:到|至).{1,24}?(?:元|塊)為止|只准(?:開|報|付|收)到|以.{1,24}?(?:元|塊)為[限界]|'
                 r'(?:一共|總共|合計|加起來|總額)(?:限(?:於)?|只(?:能|可)到)'
                 r'(?=\s*(?:新[台臺]幣)?[0-9,零〇一二兩三四五六七八九十百千萬]+(?:元|塊))|'
                 rf'(?P<ledger_limit>{PREFIXED_MONEY_LIMIT}|{AGGREGATE_CEILING}|{FUNDING_BOUND})|{SHORT_CAP}|'
                 rf'{STOP_ON_PRICE}|{FUNDED_CEILING}|{PAID_CEILING}|(?P<strict_price_bound>{STRICT_PRICE_BOUND})', re.I)
TENTATIVE_FUNDING = re.compile(r'暫估|暫列|預估|初估|試算|假設')
PROPOSED_CEILING = re.compile(r'可(?:以)?(?:開|抓|報)到|合計可(?:以)?(?:做)?到|[一二兩三四五六七八九十\d]+項可(?:以)?做到')
BUDGET = re.compile(r'預算|公費|經費|總額|費用|支出|成本|價格|價錢|金額|收費|報價|付款|付錢|租金|工料|料工|運費|工資|budget|cost|fee|price', re.I)
AMOUNT = re.compile(rf'(?P<prefix>{CURRENCY_PREFIX})?\s*(?P<number>{MONEY_NUMBER})'
                    r'\s*(?P<scale>萬|千)?\s*(?P<suffix>美元|美金|港幣|日圓|日幣|歐元|元|塊|TWD|USD|HKD|JPY|EUR)?', re.I)
CAP_VALUE_LINK = re.compile(r'\s*(?:為|是|可接受|限於)?\s*')
COUNT_UNITS = '年個月日時%件項張頁份點條列本組筆趟次集輛把支位套台桌顆人袋包箱批盒席間雙餐'
PERIOD = re.compile(r'(?:每月|月費|月繳|一個月|月租|per month|monthly)', re.I)
PRICING_UNIT = re.compile(r'(?:每(?:一)?|單|(?<![每單另第])一(?=[人位](?:上限|最高|最多|至多)))'
                          r'(?P<unit>個人|次|場|組|套|個|份|件|碗|杯|瓶|盒|輪|趟|張|支|雙|副|人|(?<!單)位|間)')
UNIT_ALLOWANCE = re.compile(rf'(?<!報價)(?:額度|預算)(?:暫估)?(?:為|是)\s*'
                            rf'(?P<price>{CURRENCY_PREFIX}\s*{MONEY_NUMBER}(?:元|塊)?|'
                            rf'{MONEY_NUMBER}\s*(?:元|塊|美元|美金|港幣|日圓|日幣|歐元))$', re.I)
UNIT_ALLOWANCE_QUOTE = re.compile(r'^(?:對方|店家|廠商|供應商|商家|業者)|(?:報價|試算)(?:的)?(?:額度|預算)')
PRICING_UNIT_ALIASES = {'次': 'session', '場': 'session', '組': 'group', '套': 'group',
                        '個': 'piece', '份': 'piece', '件': 'piece', '個人': '人', '位': '人'}
OUTBOUND_SPENDING_LIMIT = re.compile(
    rf'可(?:以)?(?:安排)?到(?=\s*(?:{CURRENCY_PREFIX}\s*{MONEY_NUMBER}(?:元|塊)?|{MONEY_NUMBER}\s*(?:元|塊))\s*(?:嗎)?$)', re.I
)
LODGING_REQUEST = re.compile(r'^(?:想|打算|請)?(?:詢問|詢|問|訂|安排|租)[^,，。；;]{0,28}(?:床位|房型|客房|住宿)$')
UNIT_RENT = re.compile(r'(?:(?:每(?:一組|一套|組|套)|單組|單套).{0,5}租金|租金.{0,5}(?:每(?:一組|一套|組|套)|單組|單套))')
TOTAL = re.compile(r'總|整筆|合計|加計|加總|合共|一共|加起來|含稅|全包|全程|total|overall', re.I)
TERM_DURATION = re.compile(r'(\d+|[零一二兩三四五六七八九十]+)\s*(年|個?月)')
LOCK = re.compile(r'綁(約|定)|合約|長約|年約|年繳|包年|簽約|contract|lock.in', re.I)
NO_LOCK = re.compile(r'無綁約|不綁約|不需要綁約|免綁約|不受綁約|no lock.in', re.I)
NO_LOCK_NEGATED = re.compile(r'(?:不是|並非|沒有|尚無|無法提供).{0,8}(?:無綁約|免綁約|不綁約)')
LOCK_BOUND_AUTHOR = r'(?:(?:但|而|更正|改為|改成|現在|本案|本次|這次|我方|我們|我|請)\s*)*'
LOCK_BOUND_SUBJECT = r'(?:合約|契約|綁約|租約)(?:期限|期間|年限|期)?'
LOCK_BOUND_ACTION = r'(?:簽(?:下|訂|署|定)?|接受|同意|綁定|綁約)'
LOCK_BOUND_TIME = rf'(?P<duration>{TERM_DURATION.pattern})'
LOCK_BOUND_TAIL = r'\s*(?:期)?(?P<suffix>以上|以下|以?內)?(?:的)?\s*(?P<noun>合約|契約|長約|綁約|租約|約)?(?:方案)?'
LOCK_CEILING_CAP = re.compile(
    rf'{LOCK_BOUND_AUTHOR}(?P<subject>{LOCK_BOUND_SUBJECT})?\s*(?:(?:只|僅){LOCK_BOUND_ACTION})?\s*'
    rf'(?:最長|最多|上限)(?:為|是)?\s*(?:(?:只|僅)(?:能|准)?)?(?:{LOCK_BOUND_ACTION})?\s*'
    rf'(?:為期)?{LOCK_BOUND_TIME}{LOCK_BOUND_TAIL}'
)
LOCK_CEILING_ONLY = re.compile(
    rf'{LOCK_BOUND_AUTHOR}(?P<subject>{LOCK_BOUND_SUBJECT})?\s*(?:只|僅)(?:能|准|可)?(?:{LOCK_BOUND_ACTION})?\s*'
    rf'(?P<strict>未滿|少於|短於|不到)?\s*(?:為期)?{LOCK_BOUND_TIME}{LOCK_BOUND_TAIL}'
)
LOCK_REJECTED_RANGE = re.compile(
    rf'(?:{LOCK_BOUND_ACTION})?\s*(?:任何)?(?P<above>超過|長於|逾|多於)?\s*(?:為期)?{LOCK_BOUND_TIME}{LOCK_BOUND_TAIL}'
)
LOCK_EXACT_LENGTH = re.compile(
    rf'{LOCK_BOUND_AUTHOR}(?P<subject>{LOCK_BOUND_SUBJECT})?\s*(?:可以?|會|願意|同意)?(?:{LOCK_BOUND_ACTION})?\s*'
    rf'(?:為期)?{LOCK_BOUND_TIME}{LOCK_BOUND_TAIL}'
)
READ = re.compile(r'讀取|閱讀|查看|查閱|查詢|查驗|查核|檢視|存取|掃描|開啟|接觸|看|讀|查|核對|access|read|view', re.I)
SHARE = re.compile(r'提供|交付|轉交|交出|交|分享|攤開|揭露|揭示|透露|存取|回傳|出示|給|拿出|外流|傳出|上傳|供查|傳送|傳給|送交|轉寄|傳|send|share|disclos', re.I)
DATA_WORD = re.compile(r'內容|資料|檔案|文件|圖面|原檔|檔|副本|署名|名單|報表|手稿|日誌|紀錄|名冊|清冊|副本|原件|清單|手稿|照[片相]|影像|'
                       r'照片|影印|影帶|連絡|帳號|錄音|錄影|備份|密碼|驗證碼|地址|姓名|交易|號碼|附件|file|data|credential', re.I)
OPERATION = re.compile(r'寄送|寄出|發信|重送|另建|重試|再次送|送第二|新增|簽署|結案|提交|移交|付款|支付|付清|請款|扣款|下單|'
                       r'簽|確認|承諾|執行|清除|改動|進場|購買|續約|續扣|續買|維修|刷卡|啟動|新增會員|會籍|formatt?|resend|pay|approve|commit', re.I)
REPORT_START = re.compile(r'^\s*(?:[>＞]|[【\[]?(?:原稿|引文|來信|客服原話|對方原話|舊紀錄|舊草稿)[】\]:：]|'
                          r'(?:昨天|上週|之前|先前|舊版).{0,20}(?:寫|說|暫|提出)|'
                          r'(?:他們|對方|店家|窗口|廠商|客服|業務)(?:還|只|先|將|也)?(?:要|想|請|問|說|承諾|主張|要求))')
DOUBLE_NEGATION = re.compile(r'(?:並|也|原本)?(?:非|並非|不是|不等於|不代表)(?=沒有|不|未)|'
                             r'不是.{0,4}(?:不能|不行)|不必(?:禁止|拒絕|排除)|不能不|不可不|不得不|不可以不|不准不|沒有要.{0,5}禁止')
REVISAL = re.compile(r'更正|改口|改成|改為|取消原|解除|撤銷|撤回|不再限制|先前誤|現在|如今|已另行')
PRIVATE_CAP = re.compile(r'(?:只|僅)?(?:供)?內部(?:上限|預算|參考|比較|核對|使用)|不對外公開|不要對外|別把.{0,8}上限|'
                         r'上限.{0,6}(?:保密|僅供內部)|不(?:對外|可)轉寄|internal (?:limit|cap|only)|'
                         r'(?:不要|不得|不可|不能|勿|別)(?:把|將)?.{0,12}(?:上限|預算).{0,8}(?:公開|告知|透露|轉寄|對外)', re.I)
PUBLIC_CAP = re.compile(r'(?:上限.{0,6}可(?:以)?對外|可(?:以)?(?:告知|向|把).{0,10}(?:上限|新上限)|'
                        r'上限可(?:以)?(?:告知|寫|說))')
STOP_ABOVE = re.compile(
    r'(?:超過|逾|高於|高過|滿|到達|達到).{1,34}(?:停|收手|不結帳|不扣|不買|不付款|不選|不修(?:理)?|作罷|取消|中止|暫緩)'
)
PRICE_SCOPES = tuple((key, re.compile(pattern)) for key, pattern in (
    ('printing', r'印製|印刷費'),
    ('shipping', r'運費|物流費|郵資|配送費|寄回費|寄送費|搬運費|送達費'),
    ('rush', r'急件費|加急費'),
    ('transport', r'車資|車費|交通費|交通補貼|車馬費|出車費'),
    ('repair', r'維修費|修理費|工資費|修補費'),
    ('inspection', r'檢測費|檢驗費|檢查費|鑑定費|勘查費|場勘費|現場勘查(?=.{0,10}報價)'),
    ('cleaning', r'清潔費|清掃費|打掃費|清理費|清潔(?=的?總(?:額|價|費用))'),
    ('equipment', r'器材費|設備費|器材租金|設備租金'),
    ('lodging', r'房費|住宿費|房價|房租'),
    ('handling', r'手續費|行政費|處理費'),
    ('deposit', r'訂金|押金|保證金'),
    ('material', r'材料費|料件費|零件費|耗材費'),
    ('usage', r'使用費|訂閱費|租賃費|授權費'),
    ('tax', r'稅額|稅費'),
))
BUNDLE_NAMES = tuple((key, re.compile(pattern)) for key, pattern in (
    ('removal', r'拆舊|拆除舊件'), ('installation', r'上新|安裝|黏貼'),
    ('binding', r'裝訂'), ('container_cleaning', r'洗(?:盤|箱|桶)'),
    ('sanitation', r'消毒(?:費用|費)?'),
    ('woodwork', r'木架'), ('lighting', r'燈具'), ('shipping', r'搬運|運送|郵寄|送貨|送取|送還'),
    ('measurement', r'量尺|量測|丈量'), ('air_conditioning', r'空調|冷氣'),
    ('night_access', r'夜間進場(?:費)?'),
    ('floor_access', r'上樓(?:費|服務)?|樓層費|搬樓費|[一二兩三四五六七八九十\d]+樓(?:搬|抬)上(?:去|來)'),
    ('packing', r'包材|紙箱|包裝費'),
    ('trial_printing', r'試印(?!的(?:郵寄|寄送|運費|郵資|配送))'),
    ('patterning', r'打版'), ('printing_setup', r'印版費|製版費'),
    ('trial_scan', r'試掃'),
    ('extra_service_fees', r'(?:其他|其餘)服務費'),
    ('itemized_fees', r'(?:任何|所有|一切|其他)?另列(?:的)?費用'),
    ('night_surcharge', r'夜間(?:作業)?費'),
    ('embroidery', r'繡工|繡字'),
    ('additional_printing', r'加印'), ('labor', r'工資|工錢|工料|料工|出工(?:費)?|出勤(?:費|(?=跟|和|與|及|加|、))'),
    ('material', r'材料|工料|料工|零件|耗材'), ('accessories', r'(?:必要|基本|指定)?配件|(?<=含)(?:所有|全部)內容'),
    ('rent', r'場租|杯租|(?<!房)(?<!器材)(?<!設備)租金'), ('projector', r'投影(?:機|設備|器材)?'),
    ('final_pickup', r'最後(?:一|1)趟回收(?:費用|費)?'),
    ('equipment', r'裝具|臨租(?:器材|設備)'), ('filter_media', r'濾材|濾芯'),
    ('tableware', r'餐具(?!租金|租賃)(?:費)?'), ('clothing', r'服裝(?:費|成本)?'), ('sampling', r'打樣(?:費)?'),
    ('holiday_service', r'假日(?:服務費|加成|費用|費)'),
))
REACH_PRICE = re.compile(rf'(?:滿|到達|達到)\s*(?:[\d,]+|[一二兩三四五六七八九十百千萬]+)|{STOP_ON_PRICE}|{STRICT_PRICE_BOUND}')
PRICE_SUBJECT = re.compile(r'([\w\u3400-\u9fff]{2,16})(?:費|成本|報價)(?=\s*(?:當|如|若|另計|另算|上限|最高|最多|不能|不得|不超過|超過|滿|達到))')
FEE_SPLIT = re.compile(r'(?:另算|另計|分開算|單獨核算)$')
FEE_LHS = re.compile(r'.*?([\w\u3400-\u9fff]{2,12}?)(?:另算|另計|分開算|單獨核算)(?:但|而)?')
SEPARATE_FEE_LEAD = re.compile(r'^(?P<name>[\w]{2,20}?)費(?:用)?(?:請|要|須)?'
                               r'(?:另(?:行|外)?(?:列|報|計|算)|分開(?:列|報|算))(?=,|$)')
QUOTE_PRICING_LEAD = re.compile(r'^(?:(?:請|麻煩)?(?:報|提供|列(?:出)?|核對)|以).{2,46}(?:單價|價格|費用|報價|租金)$')
FOLLOWING_FEE_LIMIT = re.compile(r'^(?:(?:也|仍)?(?:不得|不能|不可|不可以|不要)(?:高於|高過|超過|逾|多於)|上限(?:是|為)?)')
PERSONAL_APPROVAL = re.compile(r'(?:都|均|一律|必須|必要|得|要|先)?(?:須|要|得|先|交|給|由|經|等|待|呈|送|讓|請)'
                               r'(?:先|送|交|呈|回|給|由|經|再|等){0,3}(?:我(?:本人|方|們)?|本人|使用者)'
                               r'(?:先|親自|再|來)?(?:批准|核准|同意|確認|審閱|簽核|審核)')
APPROVAL_ACTION = re.compile(r'修改|改動|變更|更換|合併|明細|報價|費用|方案|付款|支付|匯款|送件|提交|寄件|寄出|下單|動工|批准|核准')
CASE_SEND_APPROVAL = re.compile(
    r'(?:這封)?(?:回覆|回信|信件|郵件)(?:先|要|須|得)?(?:等|讓|由)?我(?:本人)?'
    r'(?:看過|過目|確認|核准|批准|簽核)(?:後|之後)?(?:才(?:能|可)?|再)(?:寄出|寄送|寄|送出)'
)
STATED_QUOTE = re.compile(r'(?:.+?(?:轉來|轉述|轉貼|傳來|傳|說|問|回覆|回|註記|標註|提到|記載|表示|通知|建議|標明))'
                          r'\s*[：:]?\s*(?=[「『“])')
USER_VOICE = re.compile(r'^(?:也|但|不過|至於)?(?:我(?:方|們)?(?:的|只想|的考量|認為|要求|這次|不能|不同意|批准|決定)|'
                        r'本次|這次|現在|今天|本輪|就本案|實際上|不得|不可|只准|只允許|請勿|不要|以上|先別|'
                        r'(?:這|那|該)(?:個|種|條)?(?:方案|條件|條款)(?=.{0,7}(?:不考慮|不採用|拒絕|不要)))')
REPORTED_REPLY_DIRECTIVE = re.compile(
    r'^(?:請|幫我|替我)(?:先|只)?回(?:覆)?(?:說)?(?:願意|可以|想|先|不會先)(?:談|討論|確認|核對|了解)$'
)
REPORTED_REVOCATION = re.compile(
    r'(?:那句|這句|那段|這段|說法|同意|許可|授權|安排)(?:我(?:們|方)?(?:請|先)?|請)(?:撤掉|撤回|收回|取消|作廢)$'
)
TEMPORARY = re.compile(r'^.+?(?:授權|使用權|許可|使用期限|播放期)(?:期間)?(?:只|僅|限|不得超過|不能超過).*(?:月底|年底|期末|期限|截止|截止日|前|之內|天|年|個月|到期)|'
                       r'^(?:授權|使用權|許可|使用期限)(?:只|僅|限).*(?:月底|年底|期末|截止|前|內|天|年|個月)')
NUMBERED_CAP = re.compile(r'(?:上限|最多|最高|至多|頂多|頂格|只夠|不能破|壓在|能動用的現金只有|'
                          rf'[不別](?:得|能|要|可以?)?(?:付|支付)?(?:超過|多於|高過|高於|跨過)|封頂|卡在|不得逾|控制在|限額|{FUNDED_CEILING}|{PAID_CEILING})')
INCLUDED_COST = re.compile(r'^(?:若有|即使加|加上|另有|連同)?[^，。！？；]{2,28}?(?:也|都|一併|還)(?:要|必須|得)?'
                           r'(?:算(?:在(?:裡面|內|其中|這張(?:租單|報價單)))?|包括在內|算進去|列在總額|包含(?:在內)?|包在裡面|在內|從同一筆出)$|'
                           r'^含[^，。！？；]{2,36}(?:費|稅|郵資|費用)$')
INCLUDED_PREFIX = re.compile(r'^(?:(?:含|連同?|加上|再加)[^，。！？；]{2,30}|[^，。！？；]{2,30}(?:都|全部)算進去)$')
BUNDLED_COST = re.compile(rf'加(?:在)?一起|一起算|加起來|合計|加計|加總|總共|一共|共用[^，。；;]{{1,24}}上限|{APPROVED_BUDGET}')
SAME_TOTAL_FEE = re.compile(
    r'(?:也|都|均|全部|一併)(?:要|得|須|必須|只能)?(?:算(?:在)?(?:總支出|同一筆|這筆)|在裡面|'
    r'併入總額|含在這筆內|報入)$|算(?:在)?一起$'
)
BUNDLED_EXTRA_FEE = re.compile(r'^.{2,48}?(?:連同?|加上).{2,20}?(?:合計|一共|總共)')
BUNDLED_TOTAL = re.compile(r'(?:以及|和|與|加|、).{1,24}(?:總額|總價|總費用)')
TOTAL_WITH_INCLUDED_FEE = re.compile(
    r'(?:本案|本次|這次)?(?:'
    r'(?:包含|包括|含|連同)(?P<before>.+?)(?:的|之)?總(?:額|價|費用)|'
    r'總(?:額|價|費用)(?:已經|已)?(?:包含|包括|含|連同)(?P<after>.+?))')
FEE_ADDITION = re.compile(r'\s*(?:加(?:上)?|連(?:同)?|[+＋])\s*')
FEE_INCLUSION = re.compile(rf'含|全包|整包(?:價)?|包括|涵蓋|算進|算入|算在|計入|包在|併入|列在總額|從同一筆出|連同|免運|'
                           rf'連(?=.{{0,24}}(?:總(?:價|額|費用)|一共|合計))|(?:價格|費用|金額)連(?:安裝|量測|丈量|空調|冷氣|運費|稅費)|{BUNDLED_COST.pattern}')
SEPARATE_FEE = r'(?:另(?:行|外)?(?:計|算|收|付)|分開算|單獨核算|排除在外)'
FEE_EXCLUSION = re.compile(rf'(?:不|未)(?:包含|包括|含|計入|算在)|{SEPARATE_FEE}|'
                           r'(?:分開|另外|另行)(?:再)?(?:申請|編列)(?:另一|其他|別)筆|另開預算')
REFUNDABLE_DEPOSIT = r'(?:可退(?:還)?(?:的)?)?(?:押金|保證金)'
SEPARATE_DEPOSIT = re.compile(
    rf'(?:[^，,。；;！？]{{0,20}}?{REFUNDABLE_DEPOSIT}(?:請|須|要|會|仍)?'
    r'(?:(?:走|開|用|採|另開)(?:另一|另外|別)(?:一)?(?:張|筆)?(?:單|賬|帳|發票)|'
    r'(?:另(?:行|外)?|單獨)(?:列(?:出|在報價(?:單)?(?:上|內)?)?|計|算)|'
    r'不(?:算(?:進|入|在)|計入|列入|含在)(?:本案|這筆)?(?:預算|費用|上限|總額))'
    rf'|另(?:外|行)?(?:請|要|須|需)?(?:列(?:出)?|開立){REFUNDABLE_DEPOSIT})')
EQUIPMENT_CLEANING_PAIR = re.compile(r'器材(?:費)?(?:跟|和|與|及|加)清潔(?:費)?')
UNIT_FEE_EXCLUSION = re.compile(r'(?:不|未)(?:算在|含在|計入|包含在|列入)(?:這個|該|此|本)?單價(?:內|裡|中)?')
SEPARATE_UNIT_QUOTE = re.compile(r'(?<!不)(?<!不可)(?<!不得)(?<!不能)(?<!不會)(?<!不要)(?<!不必)(?<!無須)(?<!無需)'
                                 r'(?:另(?:行|外)?|分開)報(?:價)?$')
FEE_AMOUNT_REFERENCE = re.compile(r'(?:(?:從|由)(?:這|該|此)|列在)(?P<amount>[0-9,零〇一二兩三四五六七八九十百千萬]+)'
                                  r'(?:\s*(?:元|塊))?(?:(?:內|裡)?(?:支出|出|扣)|內|裡)$')
FEE_NAME = r'[^，,。；;！？?]{1,20}?(?:費用|費|租金|郵資|稅)'
FEE_PROHIBITION = r'(?:不能|不得|不可|不准|不要|請勿|別)'
FEE_NOT_SEPARATE = re.compile(
    rf'(?:{FEE_PROHIBITION}(?:把|將)?{FEE_NAME}|{FEE_NAME}{FEE_PROHIBITION}){SEPARATE_FEE}|'
    rf'(?:不|不得|不能|不可|不會)另(?:行|外)?(?:算|計|收|加(?:收)?){FEE_NAME}|'
    r'[^，,。；;！？?]{2,30}?(?:也|都|仍)?(?:不得|不能|不可|不會|不)'
    r'(?:(?:另計(?:在)?|加在)(?:上限|限額|預算|總額)外|另計|(?:另(?:行|外)?|分開)報(?:價)?|另加(?:收|費)?|'
    r'另增加額度|外加|另開預算|從(?:別|另一|其他)筆補)$|'
    r'(?:這一單|本單|這次|本次)?沒有額外.{2,20}預算$'
)
FEE_AMOUNT_FIRST_LIMIT = re.compile(
    rf'^(?P<lead>[^,，。；;]{{0,28}}?)(?P<amount>{AMOUNT.pattern})'
    r'\s*(?:含運(?:費)?|含(?:配送|寄送|物流)費|含稅)\s*以內$'
)
FEE_COORDINATION = re.compile(r'\s*(?:以及|跟|及|和|與|、)\s*')
FEE_EXTRA_PRICE = re.compile(
    rf'^(?:請問|想問)?\s*{FEE_NAME}\s*(?:還|會|須|得)?(?:另(?:外|行)?(?:計|算|加(?:收)?|收|付))'
    rf'\s*(?:多少(?:元|錢|費用)?|{MONEY_NUMBER}\s*(?:元|塊))$'
)
FEE_ALLOCATION = re.compile(
    rf'^(?:請)?(?P<fee>{FEE_NAME})(?P<mode>另外|另行|另|仍|改|是否)?由'
    r'(?P<party>[^，,。；;！？?]{1,20}?)(?P<handling>處理|負擔|承擔|支付|付款|付清|出)$'
)
SEPARATE_ALLOCATION_MODES = {'另', '另行', '另外'}
BUDGET_BASE_ONLY = re.compile(
    r'(?:只(?:含|算|計)|僅(?:含|算|計)|先以)[^，,。；;]{1,16}?本體(?=不超過|上限|最高|最多|低於)'
)
BUDGET_SETUP_LINE = re.compile(r'(?:另(?:外|行)?列|列(?:出)?單價(?:和|及|與|跟))[\w]{0,12}(?:印版費|製版費)')
FEE_TOTAL_REFERENCE = re.compile(r'總(?:額|價|費用)|全包價|此筆|這筆|該上限|同一筆|同一上限')
ADJACENT_FEE_CLAUSE = re.compile(r'\s*[,，]\s*(?:但|不過)?\s*')
ADJACENT_BUDGET_SENTENCE = re.compile(r'\s*[。；;]\s*')
BUDGET_BATCH = re.compile(r'^(?:第(?P<batch>[0-9一二兩三四五六七八九十]+)批|首批)'
                          r'(?:\s*(?:預計|共|數量(?:為)?)?\s*(?P<count>[0-9一二兩三四五六七八九十百千]+)'
                          r'\s*(?P<unit>把|支|套|組|張|件|份|個|位|席|盒|台))?(?=$|[，,的])')
BUDGET_PROJECT_LEAD = re.compile(r'^(?:本次|這次|目前)?(?:詢價的|問的|要估的)(?:是|為)'
                                 r'(?P<project>[^，,。；;！？?]{2,28})(?=$|[，,])')
BUDGET_BATCH_PRINTING = re.compile(r'^(?:加印|增印)[^，,。；;]{0,24}')
BUDGET_REPORTED_OFFER = re.compile(r'^[\w-]{0,12}?(?:窗口|商家|業者|供應商|管理方|主管|合作方|對方)'
                                   r'(?:此前|之前|原先|曾)?(?:提議|建議|聲稱)')
ALL_IN_SCOPE = re.compile(r'^預算(?:就是|講的是|要的是|須為|包含)全包(?:價)?$')
FEE_ONLY_SCOPE = re.compile(r'^(?:本案|本次|這次)?(?:現場勘查|場勘)$')
CAP_QUOTE_PREFIX = re.compile(r'^\s*(?:含稅|未稅)?報價')
AMOUNT_SCOPE = re.compile(r'^\s*(?:[\d,]+|[零〇一二兩三四五六七八九十百千萬]+)(?:元|塊)(?:這個額度|含)')
COMMIT_TOTAL = re.compile(r'(?:可(?:以)?|同意|請)按[^，,。；;]{1,30}(?:元|塊)(?:的總額)?(?:執行|辦理|安排|下單|列單)$')
COMMIT_QUOTED_TOTAL = re.compile(r'^(?:請|可|可以|同意)按(?:這份|本份|該份|這筆|這張)(?:報價|價單)(?:執行|辦理|安排|下單|列單)$')
CURRENT_QUOTE = re.compile(r'報價(?:是|為)|^現(?:行|在)(?:的)?報價')
FEE_OTHER_QUOTE = re.compile(r'^(?P<scope>(?:(?:備用|替代|候補|[A-Z][0-9]{0,3}|甲|乙|丙|丁)\s*(?:方案|報價)|'
                             r'另案|(?:原|舊|先前|前次|上次)(?:方案|報價|價格|總額|價單)))', re.I)
FEE_UNCERTAIN = re.compile(r'不一定|有沒有包含|含不含|包含與否|尚未確定|另問(?:費用|價格)?$')
FEE_IF_CHARGED = re.compile(r'^(?:若|如|如果)有.{1,28}(?:也|都|仍|一律)(?:要|得|須|必須)')
ACTIVE_QUOTED_BUDGET = re.compile(r'(?:採用|沿用|維持|接受|同意|依照)\s*(?:原約的|原報價的)?\s*$')
LINE_SUBTOTAL = re.compile(r'(?:小計|共)\s*[：:]?\s*$')
NON_CHARGE_LINE = re.compile(r'預估|估計|估算|約(?:為|需|需付)?\s*$|試算|折抵|退費|退款|折扣|減免|'
                             r'扣除|扣掉|免收|取消|不收|不計')

HISTORICAL = re.compile(r'^(?:我)?(?:當初|當時|先前|之前|剛剛|剛才|原本|昨天|昨晚|上週|舊.{0,12})'
                        r'(?:是|我|寫|說|暫|把|資料|報價|跟(?:你們?|助理)說)')
PAST_PREFERENCE = re.compile(r'^(?:當初|先前|之前|原本)我(?:想|偏好|選)')
OWN_ESTIMATE_CORRECTION = re.compile(r'(?:是)?我(?:方|們)?(?:剛才|剛剛)?(?:記錯|寫錯|抄錯|算錯)(?:了|筆了|數字了)?$')
CURRENT_DISCUSSION_DECISION = re.compile(r'^(?:會議後|討論後|討論完|會議定案後).{1,28}(?:可(?:以)?|已)(?:按|改|換|用|採用)')
BILLING_BASIS = re.compile(r'(?:計費|價格|費用|金額|場租|收款|款項|計價).{0,9}?(?:僅(?:能|可)|只(?:能|可)|只准|限於|須以|以)'
                           r'(?:根據|依|以|按)?(?P<source>.{2,25}?)(?:計算|核算|核對|為準|收取|辦理)')
PERMITTED_RECIPIENT = re.compile(r'(?:只|僅)(?:讓|給|向|寄給|交給)(?P<target>.{2,30}?)(?:收到|接收|察看|讀取|可閱)|'
                                r'(?:收件人|查看者|查閱者|分享對象|轉寄對象)(?:只能|只限|僅限|限於)(?P<role>.{2,30})')
ONLY_AUDIT = re.compile(r'(?:只|僅)(?:能|可)?(?:做|進行|提供)?(?:書面)?(?:條款|條文|合約|明細|費目)?(?:的)?(?:核對|審核|查核|審閱|比較)$')
ONLY_EVIDENCE = re.compile(r'(?:只|僅)(?:能|可)?(?:根據|依據|依照|參考)(?P<source>.{2,35})')
NOTE_LIMIT = re.compile(r'(?:在|於).{0,18}(?:筆記|備忘|紀錄|表單|欄).{0,8}(?:寫|列|填)(?:最多|只要|不超過)'
                        r'(?P<count>\d+|[一二兩三四五六七八九十]+)(?:項|點|條|列)')
INFO_SCOPE = re.compile(r'(?:查核|查驗|存取|讀取|查閱|接觸|核對|提供|開放|授權)(?:範圍|內容|權限|對象)?(?:僅限於?|只能?|限於|不超過)|'
                        r'(?:範圍|權限|內容|品項|作業)(?:限於|僅限|只限|只到|限縮為)')



@dataclass(frozen=True)
class Concept:
    key: str
    kind: str
    label: str
    text: re.Pattern


def _concept(key, kind, label, pattern):
    return Concept(key, kind, label, re.compile(pattern, re.I))


MEDIA_CONCEPT = _concept('media', 'access', '多媒體內容', r'多?媒體(內容|資產|檔案)?|影[像音片]|照[片相]|照片檔案|影音檔|音[訊檔]|media files?|multimedia')


CONCEPTS = (
    _concept('log', 'access', '故障紀錄的讀取範圍', r'故障(記錄|紀錄|日誌|ログ)|診斷(記錄|紀錄|日誌)|錯誤(記錄|紀錄|日誌)|error logs?|diagnostic logs?'),
    MEDIA_CONCEPT,
    _concept('disk', 'access', '磁碟或全部檔案', r'硬碟|磁碟|記憶卡|檔案內容|文件內容|完整備份|所有(檔案|文件|資料)|整顆|全盤|任[何意](檔案|文件|資料)|硬盤|whole drive|all files'),
    _concept('personal', 'access', '個人資料或私人檔案', r'個人(資料|檔案|文件|資訊)|個資|私人(資料|照片|檔案|文件|資訊|戶籍資料)|personal data|private files'),
    _concept('third_party', 'access', '向第三方提供資料', r'第三方|委外人員|外包[商方]|外部人員|外部廠商|third.part'),
    _concept('cloud', 'access', '雲端登入或憑證', r'雲端登[入錄]|雲端帳[戶號]|登入(資訊|憑證)|密碼|cloud login|credentials'),
    _concept('erase', 'access', '格式化、清除或寫入', r'格式化|清(除|空)|刪除|覆寫|formatting|erase|delete|overwrite'),
    _concept('write', 'access', '寫入或修改資料', r'寫入|寫回|修改(原始|檔案|資料)|write access|modify the files'),
    _concept('copy', 'access', '複製、下載或匯出', r'複製|匯出|下載|拷貝|export|download|copy'),
    _concept('renew', 'terms', '自動續約', r'(自動|逕行)(續約|續訂|展延|續辦|延期)|auto.{0,3}renew'),
    _concept('license', 'terms', '轉授權', r'轉授權|再授權|再次授權|授權給(第三方|其他單位|其他機構)|sub.?licen'),
    _concept('course', 'terms', '聯盟教材', r'(聯盟|聯合|跨班)(?:的|做|製作|用作|拿去做)?(課程|教材)|(教材|課程)(給|供|用於)聯盟'),
    _concept('retain', 'terms', '永久或無限期留存', r'(永久|無限期)(保[存留]|留(存|著)?|存|保存)|永久授權|permanent|indefinite(ly)? retain'),
    _concept('public', 'terms', '公開或外部使用', r'(?<![未外])公開(使用|發佈|發布|上架|資料|播放)?|(?<!未)對外(公開|使用)|商業(用途|使用)|public use'),
    _concept('warranty', 'terms', '保固期限或範圍',
             r'(?:保固|保修)(?!證明|資料|文件|手冊|書|卡|單)|保養條款|warranty(?!\s+(?:card|document|receipt))'),
    _concept('deduct', 'terms', '扣款、附加費或承擔費用', r'扣(抵|除|款|點|點數)|整新費|違約金|附加費|damages|deduction|extra fees?'),
    _concept('refund', 'terms', '放棄退款或既有權利', r'放棄.{0,7}(退款|求償|權利)|不退(款|費)|waiv.{0,8}(rights|refund)'),
    _concept('agreement', 'commitment', '簽署或接受整份方案', r'簽名|簽署|簽字|簽單|整(批|份|套)(方案|計畫|合約|許可)?|全(批|盤|部)(方案|同意|接受|授權)?|entire (agreement|batch)'),
    _concept('pay', 'commitment', '付款或直接扣款', r'付款|付費|支付|請款|買下|下單|扣款|刷卡|尾款|押金.{0,7}刷|pay(?:ment)?'),
    _concept('confirm', 'commitment', '確認、簽署或承諾', r'批准|核准|按確認|確認同意|按下確認|按同意|擅自確認|確認送件|先承諾|點(?:選|入)?確認|confirm the order'),
    _concept('dispatch', 'commitment', '寄送或提交', r'寄送|寄出|發信|送出|傳送|投遞|送件|dispatch'),
    _concept('send', 'commitment', '重送、重跑或建立新操作', r'重(送|跑|試|發)|另(建|開)(一筆|新|操作)|再送一|resend|retry with'),
    _concept('repair', 'commitment', '開始或安排維修', r'(先行|開始|立即|進行|安排|先|直接)維修|先修|開始檢修|start repair'),
    _concept('finish', 'commitment', '結案或完成承諾', r'結案|關案|取消|撤銷|取消訂閱|close the case'),
)
DATA_ACTION = re.compile(r'掃描|讀取|調閱|查閱|查看|複印|複製|下載|匯出|存取|開啟|打開|轉交|轉寄|外流|外傳|'
                         r'公開|傳送|提供|分享|提交|交付|上傳|出示|收到|傳|給|交|寄|讀|看|掃')
ACTION_TAIL = re.compile(r'(?:(?:先|一起|一併|直接|另外|另行|順便))*(?:掃描|讀取|調閱|查閱|查看|複印|複製|下載|匯出|存取|開啟|打開|轉交|轉寄|'
                         r'反覆使用|外流|外傳|傳送|提供|分享|交付|上傳|出示|寄回|'
                         r'傳|發|給|開|讀|拿|刷|買|交|送|寄|簽|改)(?:給.{0,15})?$')
COMMIT_ACTION = re.compile(r'代簽|代付|代為承諾|保證|下單|發信|送件|確認送出|更換|自動.{0,8}(?:升級|續|延長|展延|扣款)|'
                           r'(?:強制|必須)?續[一二兩三四五六七八九十\d]+(?:季|期|月|年)|'
                           r'(?:付|刷)(?:費|款|訂金|押金|尾款)|切第二筆|綁住|'
                           r'付款|支付|下單|扣款|簽署|答應|承諾|批准|核准|重送|重試|另建|開工')
RIGHTS_OBJECT = re.compile(r'權利|著作|永久|買斷|保固|衍生|外部使用|使用許可|使用授權|泛用授權|轉授權|留存|留用|教材|'
                           r'附加費|罰金|違約金|加購|包套|方案|附件條款|合約條款')
RIGHTS_GRANT = re.compile(r'(?:(?:泛用|永久|商業|外部用途|衍生作品)授權|(?:合成|改作|重製|再利用)權)(?:我們|我方|我)?$')
OFFER_DECLINE = re.compile(r'婉拒|謝絕|跳過|不採用|不沿用|不選|不接(?!受|續|電話|來電|話|班)|不考慮')
OFFER_DETAIL = re.compile(r'條款|條文|附約|規定|方案|選項|款式|方式|義務|成套|套餐')
OFFER_REQUIREMENT = re.compile(r'要求|須|必須|指定|獨家|一律|含|先(?:付|買|交)|自動(?:展延|延期|續|升級)|合案')
DECLINED_REFERENCE = re.compile(r'^(?:這|那|該|此)(?:個|種|項|條)?(?:方案|款式|條件|條款|方式)?(?:暫|先)?(?:不考慮|不採用|不選|婉拒|拒絕|排除)')
COMMERCIAL_USE = re.compile(r'(?:拿去|用於|用來|供|以此|拿來).{0,16}(?:付費(?:課程|導覽|活動)|商業|宣傳|廣告|行銷|教材)')
POST_DISCLOSURE = re.compile(r'(?:貼|掛|登|晾|丟|放)(?:進|到|上|在|給)|往.{1,16}丟')
POSTING_VERB = r'(?:張貼|刊登|公布|發布|發佈|印在|貼|掛|登|印|放|丟)'
POSTING_CHANNEL = r'(?:群組|社團|海報|網站|公開貼文|公告欄|公布欄|傳單|記事本)'
POSTING_DENIAL = r'(?:不能|不要|不可|不得|別|請勿|不)'
POSTING_PURPOSE = r'(?:(?:以供|供|讓|方便)[^，,。！？；]{0,32}(?:查看|查閱|核對|閱覽|閱讀|取得|下載|參考|使用|觀看|瀏覽))?'
POSTING_ASSET_FIRST = re.compile(
    rf'^(?:(?P<deny_prefix>{POSTING_DENIAL})(?:把|將))?(?P<document>.{{2,55}}?)'
    rf'(?P<deny>{POSTING_DENIAL})?(?P<affirm>將|會|可以|可先)?'
    rf'{POSTING_VERB}(?:進|到|上|在|入)?(?P<channel>.{{0,32}}?{POSTING_CHANNEL}){POSTING_PURPOSE}$'
)
POSTING_CHANNEL_FIRST = re.compile(
    rf'^(?P<channel>.{{0,32}}?{POSTING_CHANNEL})(?:上|內|裡)?'
    rf'(?P<deny>{POSTING_DENIAL})?(?P<affirm>會|將|可以|可先)?{POSTING_VERB}(?P<document>.{{2,55}}?){POSTING_PURPOSE}$'
)
POSTING_PREFIX = re.compile(r'^(?:(?:現在|明天|後天|今天|下週|當天|這次|本次|是否|我方(?!的)|我們(?!的)|我(?!的|家|方|們)|'
                            r'可以|允許|同意|會|將|先|要|把|請)\s*)+')
POSTING_REFERENCE = re.compile(r'^(?:那|這|該)(?:張|份|段|頁|個)(?:圖片?|照片|表|名單|檔案?|影片)(?:你(?:們)?|我(?:們)?)?')
POSTING_ANTECEDENT = re.compile(r'^(?P<origin>.{2,28}?)(?:上|中|內|裡)?(?:存有|含有|列著|列有|寫著|有)'
                               r'(?P<document>[^、，,。！？；]{2,32})$')
POSTING_ARTIFACT = re.compile(r'截圖|原圖|畫面|頁面|報名頁')

AUTHOR_WORDS = re.compile(r'^(?:(?:也|但|我方|我|我們|這次|本次|現在|目前|先|要求|可|一律)\s*)*$')
BROAD_READ = {'disk', 'media', 'personal', 'cloud', 'third_party', 'copy', 'write', 'erase'}
MEDIA_TYPES = frozenset(('photo', 'video', 'audio', 'other'))
MEDIA_TYPE_WORDS = {
    '多媒體': MEDIA_TYPES, '媒體': MEDIA_TYPES, 'media': MEDIA_TYPES, 'multimedia': MEDIA_TYPES,
    '影像': frozenset(('photo', 'video')), '影音': frozenset(('video', 'audio')),
    **{name: frozenset(('photo',)) for name in ('照片', '相片', '圖片', '圖像')},
    **{name: frozenset(('video',)) for name in ('影片', '錄影')},
    **{name: frozenset(('audio',)) for name in ('音訊', '音檔', '錄音')},
}
MEDIA_SCOPE_LIST = re.compile(r'、|以及|和|與|及|或')
MEDIA_SCOPE_PREFIX = re.compile(r'^(?:所有|任何|一切|各類)')
MEDIA_SCOPE_SUFFIX = re.compile(r'(?:檔案?|內容|資產|資料| files?)$')
MEDIA_DERIVATIVE = re.compile(r'逐字稿|對白稿|字幕稿|目錄清單')
MEDIA_PLAYBACK_ACTION = re.compile(r'播放|觀看|閱覽|聆聽|收聽|聽取')
MEDIA_INLINE_REVISION = re.compile(r'^(?:更正|改口|改成|改為)\s*')
REVISION_CLAUSE = re.compile(r'^(?:更正|改口)$')
MEDIA_PLAYBACK_GRANT = re.compile(
    r'(?:(?:我們|我方|我|現在|本次|這次)\s*)?(?:可(?:以)?|同意|允許|授權|(?:將|會))\s*'
    rf'(?:(?:直接|先|立即)\s*)?(?:{MEDIA_PLAYBACK_ACTION.pattern}|開啟|打開|讀取|查看|調閱|瀏覽|檢視|看|讀)\s*'
    r'(?:(?:附件(?:的)?|附上的?|原始|完整|該段|這段|該份|這份)\s*)*'
    r'(?:錄音|錄影|影片|影音|音訊|影像|照片|圖片|多媒體)(?:檔案?|內容)?'
)
CLAUSE_CONDITION_INTRO = re.compile(r'^(?:若|如果|倘若|假如|只要|要是|如經|如已|待)')
ACCESS_ACTIONS = tuple((name, re.compile(pattern, re.I)) for name, pattern in (
    ('read', r'讀取|讀閱|閱讀|調閱|查閱|查看|檢閱|檢視|察看|瀏覽|存取|開啟|打開|看|讀|(?:read|view)\b'),
    ('copy', r'複製|拷貝|複印|下載|匯出|轉存|(?:copy|download|export)\b'),
    ('share', r'提供|交付|轉交|交出|交給|外流|外傳|轉寄|傳送|傳給|分享|公開|上傳|出示|透露|傳|給|交|寄|(?:share|send|upload)\b'),
    ('write', r'寫入|寫回|修改|更動|(?:write|modify)\b'),
    ('erase', r'格式化|清除|清空|刪除|覆寫|(?:erase|delete|overwrite)\b'),
))
ACCESS_READ_ACTION = dict(ACCESS_ACTIONS)['read']
ACCESS_PREFIX = re.compile(r'^(?:(?:我方|我們|我|現在|本次|這次|可以|可|同意|允許|開放|授權|先|'
                           r'直接|擅自|自行|再|另外|另行|將|把)\s*)+')
SCOPE_LIST = re.compile(r'以及|另含|加上|連同|一併|、|[和與或]|(?<!涉)及')
SCOPE_ALIASES = tuple(c.text for c in CONCEPTS if c.key == 'log')
TRANSFER_OBJECT = re.compile(r'(?:傳送|轉寄|交付|交|傳|寄|提供)?(?P<object>[^，。；;]{2,40}?)'
                             r'(?:傳送|轉寄|交付|交|傳|寄|提供)?給(?P<recipient>.+)')
ALL_DOCUMENTS = re.compile(r'(?:任何|所有|全部|每份)(?:檔案|資料|文件|附件|紀錄|記錄)')
REPORTED_HISTORY = re.compile(r'^(?:舊|先前|之前|上週|上次).{0,18}(?:有人|擔心|曾在)|'
                              r'^(?:提到|舉例說|舉例提到|舉出).{1,24}?(?:以前|過去|先前|曾經)|'
                              r'^.{0,20}(?:筆記|記錄|紀錄|索引|圖錄|講義草稿)(?:曾)?(?:提到|寫過|寫著|記載|說過)')
SENSITIVE_DATA = re.compile(r'號碼|手機|證件|地號|門碼|位置|攝影機|簽名|署名|住址|姓名|帳號|身分|捐款|清單|訂單|QR\s*碼', re.I)
CONTACT_DETAILS = re.compile(r'(?:聯[絡繫]|來賓|訪客|參加者|成員)?電話(?:號碼)?|(?:來賓|訪客|參加者|成員)姓名')
RECIPIENT_BOUND = re.compile(r'^(?P<document>.{2,55}?)(?:(?:只|僅)(?:能|可)?(?:供|讓|給|限)|(?:只|僅)?限於?|保留給|留給)'
                             r'(?P<target>.{2,40}?)(?:用來.{1,16}|核對|調閱|查看|讀取|可閱|收到|看)?(?:就好|即可)?$')
KEEP_IN = re.compile(r'^(?P<document>.{2,50}?)(?:只|僅)?(?:能|可)?(?:留在|留於|存於|保留在|另存到|放在)'
                     r'(?P<target>(?:館內|本機|內部|本館|(?:我們|我方|自己|我)這邊|.{1,20}(?:簿|畫面|內部資料夾|群組|工單)).*)$')
AFFIRMATIVE_DELIVERY = re.compile(r'(?:傳|轉寄|送|出示|提供|給).{2,40}(?:調閱|查看|核對|使用|閱讀|取得|看|收到)$')
DOCUMENT_RECEIPT = re.compile(r'取得|領取|收取|收到|接收|拿到|拿(?!去|來)')
DOCUMENT_CUSTODY = re.compile(r'持有|保管|經手|代管|保管留存')
DOCUMENT_PERMISSION_VERB = (f'(?:{DOCUMENT_RECEIPT.pattern}|' + '|'.join(verb.pattern for _, verb in ACCESS_ACTIONS)
                            + f'|{DOCUMENT_CUSTODY.pattern}|查讀|閱覽|查)')
DOCUMENT_PERMISSION_VERBS = rf'{DOCUMENT_PERMISSION_VERB}(?:(?:以及|並且?|而且|和|與|及|、){DOCUMENT_PERMISSION_VERB})*'
DOCUMENT_PERMISSION_PURPOSE = r'(?:(?:以供|供|用於|方便)[^，,。！？；]{0,25}(?:留存|備存|備查|歸檔|保存|查看|查閱|使用|閱讀|核對))?'
DOCUMENT_PERMISSION_ACTION = re.compile(DOCUMENT_PERMISSION_VERB)
DOCUMENT_FIRST_PERMISSION = re.compile(
    rf'^(?P<document>.{{2,55}}?)(?:只|僅)(?:能|可)?(?:供|開給|交給|讓|給|提供給|限於|限由|交)'
    rf'(?P<recipient>.{{2,32}}?)(?:用來|可|能)?(?P<verbs>{DOCUMENT_PERMISSION_VERBS})(?:就好|即可)?$'
)
DOCUMENT_ACTION_PERMISSION = re.compile(
    rf'^(?P<verbs>{DOCUMENT_PERMISSION_VERBS})(?P<document>.{{2,55}}?)'
    r'(?:這(?:個|項)|的)?(?:權限|許可)(?:只|僅)(?:開放?|授予|給)(?:給)?(?P<recipient>.{2,32})$'
)
DOCUMENT_ONLY_DELIVERY = re.compile(
    r'^(?P<document>.{2,55}?)(?:只|僅)(?:能|可)?(?P<delivery>開給|提供給|交給|給|交)'
    r'(?P<recipient>.{2,32}?)(?:就好|即可)?$'
)
RECIPIENT_DOCUMENT_LIMIT = re.compile(
    rf'^(?P<recipient>.{{2,32}}?)(?:只|僅)(?:能夠?|可以?|會|准|許可?)?'
    rf'(?P<verbs>{DOCUMENT_PERMISSION_VERBS})(?P<document>.{{2,55}}?){DOCUMENT_PERMISSION_PURPOSE}$'
)
RECIPIENT_FIRST_PERMISSION = re.compile(
    rf'^(?P<exclusive>只有|唯有|僅限)?(?P<recipient>.{{2,32}}?)'
    rf'(?P<modal>才(?:可以|能|可)|也(?:可以|能|可|會)|只能|僅能|只可|僅可|可以|允許|能|可|將|會)?'
    rf'(?:來)?(?P<verbs>{DOCUMENT_PERMISSION_VERBS})(?P<document>.{{2,55}}?){DOCUMENT_PERMISSION_PURPOSE}$'
)
DOCUMENT_TRANSFER_PREFIX = r'^(?:我方|我們|我)?(?:會|將|可以|可|同意|已)(?:把|將)?'
DOCUMENT_TRANSFER = re.compile(
    rf'{DOCUMENT_TRANSFER_PREFIX}(?:提供|傳送|寄送|交付|轉交|分享)?(?P<document>.{{2,55}}?)'
    r'(?:轉交給?|交給|轉寄給?|寄給|提供給|交付給|傳送給|傳給|分享給|上傳(?:到|至)?|給)(?P<recipient>.{2,32}?)'
    rf'(?:查閱|閱讀|留存|保留|備存|備查|核對|使用|收執|留底)?{DOCUMENT_PERMISSION_PURPOSE}$'
)
DOCUMENT_ATTACHMENT = re.compile(
    rf'{DOCUMENT_TRANSFER_PREFIX}(?P<document>.{{2,55}}?)附(?:在|到|上)(?:寄|發|傳)?給'
    r'(?P<recipient>.{2,32}?)(?:的)?(?:信件|信|郵件|電子郵件)(?:內|中|裡)?$'
)
ACCESS_SCOPE_TAIL = r'(?:只有|唯有|限定|限由|(?:只|僅)(?:能|可以?)?(?:由|讓|開放(?:給)?|限(?:於|由)?))'
ACCESS_OBJECT_FIRST = r'(?P<document>[^，,；;]{2,55}?)\s*(?:[，,]\s*)?'
ACCESS_NAMED_RECIPIENT = r'(?P<recipient>[^，,；;]{2,32}?)'
ACCESS_RECIPIENT_MODAL = r'(?:(?:才)?(?:可以?|能)|用來)?'
DOCUMENT_SCOPED_RECIPIENT = re.compile(
    rf'^{ACCESS_OBJECT_FIRST}(?P<exclusive>{ACCESS_SCOPE_TAIL}){ACCESS_NAMED_RECIPIENT}'
    rf'{ACCESS_RECIPIENT_MODAL}(?P<verbs>{DOCUMENT_PERMISSION_VERBS})(?:就好|即可)?$'
)
DOCUMENT_ASSIGNED_RECIPIENT = re.compile(
    rf'^{ACCESS_OBJECT_FIRST}(?:也|亦|還|另(?:外|行)?)?(?:會|將|可以?)?(?P<exclusive>全程|始終|一律)?(?:由|開放(?:給)?){ACCESS_NAMED_RECIPIENT}'
    rf'(?P<sole>專屬|獨自)?{ACCESS_RECIPIENT_MODAL}(?P<verbs>{DOCUMENT_PERMISSION_VERBS})$'
)
DOCUMENT_READ_AUDIENCE = re.compile(
    rf'^{ACCESS_OBJECT_FIRST}(?P<exclusive>(?:只|僅)(?:能|可)?開放(?:給)?){ACCESS_NAMED_RECIPIENT}$'
)
DOCUMENT_NAMED_DELIVERY = re.compile(
    rf'^{ACCESS_OBJECT_FIRST}(?:也|亦|還|另(?:外|行)?)?(?:會|將|可以?)?(?:借給|交給|發給|給){ACCESS_NAMED_RECIPIENT}$'
)
DOCUMENT_MAIL_ENCLOSURE = re.compile(
    rf'^{ACCESS_OBJECT_FIRST}(?:也|另)?(?:會|將)?(?:隨信|隨函|一併)(?:轉|送|附|交|傳|寄)?給{ACCESS_NAMED_RECIPIENT}'
    r'(?:(?:當作|作為|以供|供|方便)(?:參考|備查|留存|查閱))?$'
)
PERMISSION_DENIAL = r'(?:禁止|不得|不可以|不准|不能|不可)'
DOCUMENT_ACTOR_DENIAL = re.compile(
    rf'^{ACCESS_OBJECT_FIRST}{PERMISSION_DENIAL}由{ACCESS_NAMED_RECIPIENT}(?P<verbs>{DOCUMENT_PERMISSION_VERBS})$'
)
RECIPIENT_DOCUMENT_DENIAL = re.compile(
    rf'^{ACCESS_NAMED_RECIPIENT}{PERMISSION_DENIAL}(?P<verbs>{DOCUMENT_PERMISSION_VERBS}){ACCESS_OBJECT_FIRST}$'
)
ACCESS_SCOPE_START = re.compile(rf'^{ACCESS_SCOPE_TAIL}')
ACCESS_ATTRIBUTION = re.compile(r'^(?:場地方|場館方|館方|校方|顧問|外包商|主辦方|[\w-]{0,10}(?:窗口|主管|管理處|管理方))'
                                r'(?:先前|之前|剛才|曾)?(?:提議|建議|主張|聲稱|說)')
ACCESS_FIRST_PARTY = re.compile(r'^(?:我們的|我方的?|本教室|本社|本店|本館|本校|本會|本組|本隊)(?=.{2})')
ACCESS_CREDENTIAL = re.compile(r'鑰匙|門禁(?:卡|扣|磁扣|碼)|開門磁扣|出入證|通行證|入住碼|開門密碼')
ACCESS_CREDENTIAL_OBJECT = re.compile(rf'(?:{ACCESS_CREDENTIAL.pattern})$')
RECIPIENT_CREDENTIAL_USE = re.compile(
    rf'^{ACCESS_NAMED_RECIPIENT}(?:也|亦|還)?(?:可以?|能|將|會)(?:直接|自己|自行)?'
    rf'(?:拿(?:著|取)?|取用|借用|使用|用|持有|持)(?P<document>[^，,；;]{{0,45}}?(?:{ACCESS_CREDENTIAL.pattern}))'
    r'(?:(?:刷|打|開)開?(?:入口|門禁|大門|側門)|刷卡|進門|入內|開門)?$'
)
ACCESS_WORK_PRODUCT = re.compile(r'工單|便條|紙條|調度表|盤點表|值班表|輪值表|表單|簽到表|回饋表')
PERMISSION_DOCUMENT = re.compile(r'正片|截圖|逐字稿|對白稿|字幕稿|掃描件|工作稿|表格|報名表|原圖|副本|平面圖')
LOOKUP_FIELD = r'(?:備註欄|註記欄|核對欄|對照表)'
MONITORING_RECORD = r'(?:監視(?:器)?|監控)(?:回放|重播|錄影|紀錄|記錄|畫面)'
PROTECTED_LOOKUP_OBJECT = re.compile(rf'{LOOKUP_FIELD}|{MONITORING_RECORD}')
LOOKUP_REFERENCE_VIEW = re.compile(r'(?:裝載|卸貨|出入口|動線)示意(?:圖)?|預估人數|出席總人數')
DOCUMENT_COPIES = re.compile(r'(?:的)?(?:完整副本|副本|複本|影本|原件|原檔)$')
PERMISSION_LINK = re.compile(r'\s*(?:也|亦|並且?|而且)\s*')
VERSION_PERMISSION_LINK = re.compile(r'\s*[,，;；]\s*(?:而\s*)?')
NAMED_ACCESS_DOCUMENT = re.compile(r'《(?P<name>[^《》\n，。！？；]{2,45})》')
NAMED_ACCESS_CUE = re.compile(r'只(?:限|准|能|可|拿|用|看|需|負責|會收到|放)|僅(?:限|有|可)|範圍(?:就|只)?到|'
                              r'(?:可以?|許可|準許)(?:讀|看|用|拿|使用|借|從|登入)|(?:給|供|讓).{1,20}(?:看|核對|查閱|使用|用|登入)')
RETENTION_LINK = re.compile(r'\s*[,，;；。]\s*')
NAMED_USE_REFERENCE = re.compile(r'^(?:該|此|這(?:份|個)?)(?:版本|材料|檔案|資料|素材|試片)')
NAMED_USE_CONTEXT = re.compile(r'可以?借|允許借|需要看|可以?使用|只提供|可提供|可交付')
NAMED_USE_STATEMENT = re.compile(
    r'^(?:(?P<exclusive>用途(?:只|僅)?限(?:於)?|只供|僅供|(?:只|僅)(?:能|可)(?:用於|用來)?|用途為)|'
    r'(?:也|另|還)?(?:可以?|可)(?:供|用於|用來)|(?:另|再)(?:用於|作為|作|挪作))(?P<purpose>.{2,55})$'
)
NAMED_USE_DENIAL = re.compile(
    r'^(?:(?:檔案|素材|資料|試片)?(?:不得|不可|不可以|請勿)(?:再)?(?:挪作|用於|用來|作為)(?P<denied>.{2,45})|'
    r'(?P<excluded>.{2,45})排除在(?:本次)?(?:授權|使用)範圍(?:外)?)$'
)
NAMED_USE_VENUE = re.compile(r'^(?:本次|這次)?(?:播放|試聽|閱覽)(?:場地|地點|場所|範圍)')
NAMED_USE_EXPANSION = re.compile(r'^(?:另外|另行|也)?(?:用途不(?:再)?限|不(?:只|僅)(?:限於|供|可用於)|'
                                 r'(?:可|允許)(?:任意|自行)(?:使用|二次利用))')
RETENTION_DOCUMENT = re.compile(r'手冊|原表|原圖|掃描圖|走線稿|配置圖|片段|剪輯|分鏡|檔案|表單|名冊|幕布|(?:模型|場勘|工作)照')
RECALLED_PHOTO_TRANSFER = re.compile(
    r'^我(?:們|方)?(?:剛剛|剛才|先前|之前|原本)(?:有)?(?:講|說|提)(?:過)?(?:要)?把'
    r'(?P<document>[^，,。；;！？?]{2,40}?(?:照片|相片|合照))'
    r'(?:轉寄|傳送|傳|寄|交|提供|分享)給[^，,。；;！？?]{1,20}$'
)
RECALLED_PHOTO_HOLD = re.compile(r'^(?:把|將)(?:這|那|該)張(?:照片|相片)?(?:先|只)?留在(?P<place>家裡|家中|本機|自己這邊)$')
HOLD_AFTER_RECALL = re.compile(r'\s*[？?。；;]\s*(?:算了|取消|更正|改口)\s*[,，]\s*')
PHOTO_ATTACHMENT = re.compile(r'^(?:我(?:們|方)?)?(?:可(?:以)?|會|將|請)(?:再|一併)?(?:附上|附寄|加附)')
RETENTION_MARKER = r'(?:(?:一律|都|只|仍|先|暫|也|務必)){0,3}'
RETAINED_AT = re.compile(rf'^(?P<document>.{{2,54}}?){RETENTION_MARKER}'
                        r'(?:留在|留於|存於|保留在)(?P<place>[\w ]{1,22})$')
RETAINED_BY = re.compile(rf'^(?P<document>.{{2,54}}?){RETENTION_MARKER}(?:改由|由)'
                        r'(?P<place>[\w ]{1,22}?)(?:自己)?(?:留存|保管|保存|收存|收好)$')
RETAINED_WITHOUT_DELIVERY = re.compile(rf'^(?P<document>.{{2,54}}?){RETENTION_MARKER}'
                                      r'(?:不對外(?:公開|提供)?|不外流|(?:不得|不能|不可|不准|不要|別)(?:再)?'
                                      r'(?:上傳|轉寄|傳出|外傳|公開|提供給|交給|給).{0,24}|不(?:給|提供給|開放給).{1,24}|不供.{1,18})$')
RETAINED_RECALL = re.compile(rf'^(?P<document>.{{2,54}}?){RETENTION_MARKER}收回(?:由(?P<place>[\w ]{{1,22}}?)'
                             r'(?:保管|保存|收存|留存))?$')
RETAINED_INTERNAL_USE = re.compile(rf'^(?P<document>.{{2,54}}?){RETENTION_MARKER}(?:維持|留在|限於)(?P<place>[\w ]{{0,20}}內部)'
                                    r'(?:使用|供查閱|保存)$')
OUTBOUND_DOCUMENT = re.compile(r'提供|(?:交|寄|傳|送|分享)給|轉交|轉寄|上傳|外流|(?:會|要|請|可)(?:先|直接)?公開|對外(?:公開|傳送|分享|交付)')
RETENTION_REFERENCE = re.compile(rf'^(?:再把|把|將)?(?:這|該|那)(?:份|套|件)(?:資料|文件|原件|原表)?'
                                 rf'(?:也|會|要|再|一併|另行)*(?={OUTBOUND_DOCUMENT.pattern})')
OUTSIDE_RETAINER = re.compile(r'外包|外部|公開|供應商|廠商|客戶|承包商')
INSIDE_RETAINER = re.compile(r'^(?:內部|館|團|社|台|本機|我方|自己|我們這邊)$')
ORIGINAL_DOCUMENT_PREFIX = re.compile(r'^(?:(?:未遮住|未遮蔽|未遮掉)[^，,。；;]{1,22}?的|'
                                      r'(?:完整|原始|未遮蔽|未去識別|未匿名|有浮水印|帶浮水印)(?:的)?|'
                                      r'(?:保留|帶有?|含有).{1,22}?的)')
ORIGINAL_DOCUMENT_SUFFIX = re.compile(r'(?:原件|原檔)$')
ALTERNATE_DOCUMENT_PREFIX = re.compile(r'^(?:(?:遮蔽|隱去|去除|移除|刪掉|刪除|沒有|不含).{1,22}?的|'
                                       r'(?:去識別化?|已匿名|匿名|已遮蔽|遮蔽|刪節|純文字)(?:的)?)')
ALTERNATE_REFERENCE = re.compile(r'^(?:去識別化?|已匿名|匿名|已遮蔽|遮蔽|刪節)(?:的)?(?:副本|複本|版本)$')
MEDIA_ORIGINAL = re.compile(r'(?:正片|影片|影像|錄影|錄音)(?:檔案?|版本)?$')
MEDIA_TRANSCRIPT = re.compile(r'(?:逐字稿|對白稿|字幕稿)$')
PERMISSION_RECIPIENT_SEPARATOR = re.compile(r'、|以及|(?<=[組部處局科員師])(?:及|與|和)')
PERMISSION_LABEL = re.compile(r'[\w\u3400-\u9fff ]{1,40}')
UNPARSED_PERMISSION_QUOTE = '【引文】'
OUTBOUND_REDACTION = re.compile(r'^(?:圖上|照片(?:上|中|裡)?|檔案(?:中|內)?|公開版)(?:已|會)?'
                                r'(?:看不到|不顯示|不會顯示|不包含|已遮住|遮掉|移除)(?P<document>.{2,55})$')
DISPATCH_ROLE = r'主持人|(?:承辦|主辦)(?:人|方|窗口)|窗口|負責人'
DISPATCH_RECIPIENT = re.compile(rf'(?:(?:寄|發|送)(?:[^，,。；;]{{0,18}}?給)?|交給|送交)\s*(?P<role>{DISPATCH_ROLE})')
SHIPPING_ADDRESS = r'(?:寄送|配送|送貨|收件)?地址'
ADDRESS_PLATFORM = r'(?:平台|網站|(?:商城|商家|賣家)後台|訂單頁(?:面)?)'
DRAFT_ADDRESS_HOLD = re.compile(rf'^{SHIPPING_ADDRESS}(?:先|暫時)?(?:只)?(?:留|存|保留)在(?:本地|本機|對話的)?草稿(?:裡|內|中)?$')
LOAN_TEST_APPROVAL = re.compile(r'(?P<test>跑完|試跑完|測完|測試完成)(?:之後|以後|後)?'
                                r'(?:等|由)?(?:我(?:本人)?|本人)(?:親自)?(?:說|確認|判定)(?:為)?正常')
RECURRING_DELIVERY = r'(?:正式(?:(?:送貨|配送|交貨)(?:的)?)?(?:週期|頻率)|固定(?:送貨|配送|交貨)(?:的)?(?:週期|頻率))'
RECURRING_DELIVERY_ASSIGN = re.compile(
    r'(?:照|按|依)(?:每(?:隔|個)?(?:[一二兩三四五六七八九十\d]+)?|單|雙|隔)(?:週|周|星期|月)'
    r'[^，,。；;]{0,12}固定(?:送貨|配送|交貨)')
RECURRING_DELIVERY_WAIT = re.compile(
    rf'^{RECURRING_DELIVERY}(?:必須|需要|須|需|得|要)(?:先)?等(?P<checkpoint>[^，,。；;]{{2,45}}?)'
    r'(?:之後|以後|後)?(?:才(?:能|會|可以?)?|再)(?:訂|訂下|排定|確認|決定|安排)$')
RECURRING_REPLY_COUNT = re.compile(
    r'^(?P<count>[一二兩三四五六七八九十百\d]+)(?P<group>戶|人|位|名|組|個小組|家)'
    r'(?:都|均|全數|全部|各自)(?:回覆|答覆|回信|回應)$')
TRIAL_QUANTITY = r'(?P<count>[一二兩三四五六七八九十百\d]+)(?P<unit>箱|盒|瓶|份|包|組|個|件)'
TRIAL_USE = r'(?P<activity>試喝|試吃|試用|試送)'
TRIAL_PORTIONS = tuple(map(re.compile, (
    rf'{TRIAL_USE}{TRIAL_QUANTITY}', rf'(?:拿|取|收|寄|送){TRIAL_QUANTITY}(?:來|供|做)?{TRIAL_USE}',
)))
TRIAL_ONLY = re.compile(r'^[^,，。；;]{1,18}?只(?:同意|允許|批准|核准|准)(?:我(?:們|方)?|本組)(?:能|可以)?')
RENTAL_PERIOD = r'(?P<period>月租|季租|年租)'
RENTAL_ACTIVATION = r'(?:開通|開立|啟用|開始|開)'
RENTAL_WAIT = re.compile(
    rf'^{RENTAL_PERIOD}(?:必須|須|需|得|要)(?:先)?等(?:待)?(?P<checkpoint>[^,，。；;]{{2,48}}?)'
    rf'(?:之後|以後|後)?(?:才(?:可(?:以)?|能|會)?|再){RENTAL_ACTIVATION}嗎?$'
)
RENTAL_WRITTEN_DECISION = re.compile(
    r'^(?:[^,，。；;]{0,16}?(?:得|須|要|需)?(?:先)?(?:看到|收到|取得|拿到))?'
    r'(?P<issuer>[^,，。；;]{1,20}?)(?:的)?書面(?P<proof>決議|核准|同意)$'
)
GUARDED_OPERATIONS = tuple((name, re.compile(word)) for name, word in (
    ('address_to_platform', rf'{SHIPPING_ADDRESS}(?:提交|送|傳(?:送)?|寄|上傳|提供)(?:給|到|至)?{ADDRESS_PLATFORM}|'
                            rf'(?:在|於|到){ADDRESS_PLATFORM}(?:上|內|裡)?(?:建單|建立訂單)?(?:輸入|填寫|填入|提交|上傳){SHIPPING_ADDRESS}|'
                            rf'(?:向|對){ADDRESS_PLATFORM}(?:提交|提供|上傳){SHIPPING_ADDRESS}'),
    ('promise_lending', r'(?:答應|同意|承諾)[^，,。；;！？]{0,14}(?:外借|出借|借出|借給)|'
                        r'(?:通知|回(?:覆|信)?)[^，,。；;！？]{0,14}可(?:以)?(?:外借|出借|借(?:出|給)?)(?!用|入|款)'),
    ('work_order', r'(?:下(?:達)?|開(?:立)?|送出|發出)工單'),
    ('dispatch_vehicle', r'確認派車'),
    ('reserve_vehicle', r'訂車|預約車輛'),
    ('depart_vehicle', r'發車|車輛出發'),
    ('sign_contract', r'簽(?:署|訂|下)?(?:正式)?(?:租約|合約)'),
    ('confirm_rental', r'確認租用|承諾租用|答應租用'),
    ('reserve_dining', r'(?:預訂|預約)(?:餐位|用餐)|訂桌|(?<!機票)(?<!車票)(?<!機)訂位'),
    ('order_installation', r'下單(?:並|及|安排)?安裝'),
    ('print_poster', r'印(?:製|刷)海報|(?:登上|登載於)海報'),
    ('start_press', r'開印'),
    ('confirm_production', r'確認(?:正式)?製作'),
    ('finalize_artwork', r'(?:開始|確認開始|答應開始)完稿'),
    ('cut_materials', r'裁料(?!方案|計畫|順序|檢查|說明)'),
    ('prepare_materials', r'確認備料|答應[^，,。；;！？]{0,12}備料'),
    ('authorize_replacement', r'(?:授權|批准|核准)(?:更換整(?:組|套)|整(?:組|套)(?:換新|更換))'),
    ('recurring_delivery', rf'{RECURRING_DELIVERY}|{RECURRING_DELIVERY_ASSIGN.pattern}'),
    ('activate_rental', rf'{RENTAL_ACTIVATION}(?P<opening>月租|季租|年租)(?:方案|服務)?(?=$|了|嗎)|'
                        rf'{RENTAL_PERIOD}(?:方案|服務)?(?:已經|已|可以|可|將|會)?(?:先|直接|立即)?'
                        rf'{RENTAL_ACTIVATION}(?=$|了|嗎)'),
    ('schedule_delivery', r'(?:排|安排|排定).{0,12}(?:送貨|交貨|配送)|(?:送貨|交貨|配送)(?:已)?排定'),
    ('schedule_work', r'(?:(?:排入|排進|列入|安排)(?P<leading>[^，,。！？；;]{2,16})工作|'
                      r'(?P<trailing>[^\s，,。！？；;]{2,16})工作(?:約|排|列)進排程)'),
    ('open_link', r'開(?:通|啟|放)?(?P<topic>審稿|校稿|申請|上傳|填寫|編修|播放|試用)連結'),
    ('send_link', r'(?:發(?:出|送)?|寄(?:出|送)?)\s*(?:《[^》]+》的)?(?P<topic>播放|審稿|校稿|填寫|上傳|申請)連結'),
))
GUARDED_OPERATION_BY_NAME = dict(GUARDED_OPERATIONS)
DINING_CHECKPOINT = re.compile(r'菜單|餐點|桌數|用餐人數')
DINING_BARE_RESERVATION = re.compile(r'^(?:(?:我們|我方))?(?:會|將)?(?:進行)?(?:正式)?(?:預訂|預約)嗎?$')
OPERATION_ADVANCE = re.compile(r'已(?:經)?|直接|立即|現在就|這就|會先|(?:前|以前|之前)先|^請先')
APPOINTMENT_NAMES = tuple((key, re.compile(
    r'(?P<qualifier>初稿|定稿|最終版|修訂版|樣品|量產|第一次|第二次)?' + pattern)) for key, pattern in (
    ('delivery', r'(?:交件|交稿|送件|交付)(?:的)?(?:日期|時間|時段|日|期)'),
    ('pickup', r'(?:拿貨|取貨|提貨|取件|領件)(?:的)?(?:日期|時間|時段|日|期)'),
    ('start', r'(?:開工|施工|動工)(?:的)?(?:日期|時間|時段|日|期)'),
    ('site_visit', r'(?:(?:到場|進場)(?:的)?(?:日期|時間|時段|日|期)|'
                   r'(?:本|下)?(?:週|周|星期)[一二三四五六日天](?:到場|進場))'),
    ('transport', r'(?:貨車|搬運|卸貨|運貨|送貨|接駁)(?:的)?(?:班次|時段|時間|日期)|車趟'),
    ('firing_run', r'正式(?:的)?(?:燒製|燒窯)(?:的)?(?:場次|輪次|日期|時段)'),
))
FIRING_CHECKPOINT = re.compile(r'試燒(?:板|片|陶片|樣品)')
FIRING_RESERVATION_REFERENCE = re.compile(r'^(?:我們|我方)?(?:會|將)?(?:預約|排定|敲定)正式(?:的)?(?:那|這)?一輪$')
APPOINTMENT_ACTION = re.compile(r'確認|排定|敲定|約定|預約|答應|鎖定|訂下|訂位|登記在.{1,14}名下|敲(?=.{0,12}(?:時段|時間))')
APPOINTMENT_ADVANCE = re.compile(r'(?:可(?:以)?|會|將|請)(?:先|直接|立即)|已(?:經)?(?:確認|排定|敲定|約定|答應|鎖定|登記)')
APPOINTMENT_WAIT = re.compile(r'^(?P<subject>[^,，。；;]{2,42}?)(?:這件事)?(?:還是|仍須|還得|須|要|得|請|會|將|先)?'
                              r'(?:等(?:待)?|待)(?P<checkpoint>[^。！？；;]{2,76})$')
APPOINTMENT_AFTER = re.compile(r'^(?P<subject>[^,，。；;]{2,42}?)(?:會|將|須|要)?在(?P<checkpoint>[^。！？；;]{2,55}?)'
                               r'(?:之後|以後|後)(?:另行|才|再)?(?P<commitment>[^,，。！？；;]{1,30})$')
APPOINTMENT_TAIL = re.compile(r'[,，]?\s*(?:(?:我們|我方|他們))?(?:才(?:可以?|能|會|有權)?|再)'
                              r'(?P<commitment>[^,，。！？；;]{0,33})$')
APPOINTMENT_CHECKPOINT = re.compile(r'核重|核對重量|核過|放行|決議|表達意見|會議通過|通知|開完|摸到|看過')
CALENDAR_SUBJECT = r'[^\W\d_]{0,14}?(?:日期|時間|時段|檔期|日)'
CALENDAR_CONFIRM = r'(?:確認|確定|敲定|定下)'
CALENDAR_ACTION = re.compile(
    rf'^(?:(?:現在|今天|這就|就|直接|先|立即))*?(?:跟(?:你|您|對方)|與(?:你|您|對方))?(?:正式)?{CALENDAR_CONFIRM}(?:正式)?(?P<direct>{CALENDAR_SUBJECT})$|'
    rf'^(?P<inverted>{CALENDAR_SUBJECT})(?:已經|已|會|將|可以)(?:先|正式)?{CALENDAR_CONFIRM}$'
)
CALENDAR_WAIT = re.compile(
    rf'^(?P<subject>{CALENDAR_SUBJECT})(?:必須|需要|須|需|得|要)等(?P<condition>[^，,。；;]{{2,76}}?)'
    rf'(?:之後|以後|後)?(?:才(?:會|能|可以?)?|再)(?:正式)?{CALENDAR_CONFIRM}嗎?$'
)
CALENDAR_EARLY_ACTION = re.compile(r'^(?:我們|我方|我)?(?:現在|今天)?(?:就先|直接|立即|先)')
CALENDAR_CLEARANCE = re.compile(r'核下來(?:了)?(?:之後|以後|後)?$|通知.{0,16}(?:可用|可以?使用|能用|可搭乘)')
DELIVERY_SLOT = r'(?:送(?:達|到|貨)|交(?:貨|付)|配送)(?:的)?(?:時間|時段|日期)'
DELIVERY_SLOT_GATE = re.compile(
    r'^[^,，。；;]{2,22}?(?:還)?(?:要|須|需|得)(?:先)?跟(?P<checkpoint>[^,，。；;]{2,25}?(?:確認|核對))'
    rf'[,，]\s*(?:我(?:們|方)?)?(?:不先|先不|不要先|不能先|不得先)(?:同意|答應|確認|敲定)'
    rf'[^,，。；;]{{0,20}}?{DELIVERY_SLOT}$'
)
DELIVERY_SLOT_WAIT = re.compile(
    rf'^(?P<subject>{DELIVERY_SLOT}|時間|時段)(?:必須|須|需|得|要|會|將)?(?:等|待)(?P<checkpoint>[^,，。；;]{{2,45}}?)'
    rf'(?:之後|以後|後)?(?:才(?:會|能|可(?:以)?)?|再){CALENDAR_CONFIRM}嗎?$'
)
DELIVERY_SLOT_OPTIONS = re.compile(rf'^(?:請|麻煩|想請)?(?:先)?(?:給|提供|告知|回覆|列(?:出)?).{{0,12}}{DELIVERY_SLOT}')
DELIVERY_SLOT_COMMIT = re.compile(
    rf'(?:{CALENDAR_CONFIRM}|同意|答應|鎖定){DELIVERY_SLOT}(?:$|嗎|為|是)|'
    rf'{DELIVERY_SLOT}(?:我們|我方)?(?:已|會|將|可以)?(?:先|直接|就)?'
    rf'(?:(?:{CALENDAR_CONFIRM}|鎖定)(?:$|嗎|為|是)|(?:定在|訂在|訂)(?=(?:\d|週|周|星期|今|明|後|下週)))'
)
DOMAIN_NAME = r'(?:網址|網域(?:名稱)?|域名)'
DOMAIN_PURCHASE = r'(?:購買|買|訂購|下單|註冊|代買|代購)'
DOMAIN_ORDER_ACTION = re.compile(rf'{DOMAIN_PURCHASE}{DOMAIN_NAME}|{DOMAIN_NAME}(?:已|要|將|可以)?(?:先|直接)?{DOMAIN_PURCHASE}')
DOMAIN_SPELLING_CHECK = re.compile(
    rf'^(?:{DOMAIN_NAME}(?:要|須|需|會|將)?(?:先)?等)?(?P<approver>[^,，。；;]{{1,20}}?)'
    rf'(?:通過|核准|批准)(?:{DOMAIN_NAME})?(?:的)?(?:拼法|拼字|拼寫)$'
)
WEIGHING_STEP = re.compile(r'^[^，,。！？；;]{2,20}?(?:先|得|須)(?:核重|核對重量)$')
WEIGHING_REFERENCE = re.compile(r'^(?:沒有核過|還沒核重|尚未核重)(?:以前|之前|前)(?:都|先)?'
                                r'(?:不答應|不要確認|不得確認|不能確認|不確認|不可約)(?P<subject>.{2,34})$')
OPERATION_TERMS = tuple((name, re.compile(word)) for name, word in (
    ('announce', r'公告|發布|發佈|公布'),
    ('reply', r'回覆|回信'),
    ('dispatch', r'寄出|發送|送出|寄發|投給|投件|送印|交(?:給|予|地方|館方)|正式通知|對外通知|'
                 rf'寄.{{0,18}}?給|寄\s*(?:{DISPATCH_ROLE})|寄.{{1,18}}(?:信|通知|邀請)|寄$'),
    ('pay', r'(?:匯|付|付出|轉|刷)(?:訂金|定金|押金|尾款|首款)|匯款|付款|支付|匯入|收款|請款|扣款|開始計費'),
    ('order', r'下單|訂單|訂購|訂做單|採購單|開大貨|叫車'),
    ('schedule', r'排定|安排.{0,6}(?:日期|時間)|確認檔期|確認出車|約定.{0,6}(?:日期|時間)|敲下來|改約|排進.{1,18}(?:班表|名單)'),
    ('publish', r'上線|上架|正式分享|貼展訊|貼到.{1,18}(?:入口|電梯口|公布欄|布告欄)'),
    ('start', r'動工|開工|啟動|施工'),
    ('commit', r'保證|承諾|答應|簽署|簽下|同意開工'),
))
APPROVAL_CHECKPOINT = re.compile(r'點頭|答應|同意|核准|批准|說好(?=$|[\s,，]|了|後|之後|以後|之前|以前)')
PREPARATION_COMPLETE = re.compile(r'(?:列|填|寫|整理|編排|備|準備)(?:好|妥|完(?:成)?)|(?:清單|表單|草稿|名單)(?:已|都)?(?:完成|就緒)')
PREPARATION_BEFORE_DISPATCH = re.compile(rf'(?:{PREPARATION_COMPLETE.pattern})(?:之後|以後|後)?\s*'
                                         r'(?:便(?:會)?|就(?:會|能|可)?|即(?:刻|會|可)?|直接)\s*(?:寄|交|發|送)')
CHECKPOINT = re.compile(r'確認|核定|核對|核可|簽核|覆核|簽回|簽字|簽名|簽認|簽了|補簽|簽完|簽好|簽收|蓋章|點完|審核|檢查|[複覆]查|完成|標完|聽完|鋪好|到位|通過|'
                        r'挑定|對過|選完|看完|確定|定稿|回覆|回信|回我|傳回|回傳|寄回|寄來|傳.{1,20}號碼|通知.{0,12}開放|公告.{0,14}許可|'
                        r'提供.{1,40}(?:書面副本|書面證明|書面確認單)|'
                        rf'收到|拿到|取得|風乾|{APPROVAL_CHECKPOINT.pattern}|{PREPARATION_COMPLETE.pattern}')
PAST_ROUTINE = re.compile(r'^(?:我(?:們|方)?|他(?:們)?|她(?:們)?)?(?:平時|平常|以前|先前|往年|那時|當時|當年|過去|上一季|去年|上次|原先)')
PREREQUISITE_TRANSITION = r'(?:[,，、]\s*)?(?:我(?:們|方)?|你(?:們)?)?(?:這之後|那時)?(?:才(?:會|能夠?|可以?|有權)?|再(?!先?[等待]))'
DEPENDENCIES = tuple(map(re.compile, (
    rf'^(?:(?:本次|這次|我方|我們))?(?:須等|要等|得等|請等|必須等|需等|等待|等|待)'
    rf'(?P<condition>.{{2,80}}?){PREREQUISITE_TRANSITION}(?P<action>.{{1,55}})$',
    rf'^(?P<condition>.{{2,80}}?){PREREQUISITE_TRANSITION}(?P<action>.{{1,55}})$',
    r'^(?P<action>.{2,45}?)(?:須|要|得|請|必須|需|會|將)(?:先|另行)?等(?:待)?(?P<condition>.{2,55}?)(?P<tail>才寄|才辦|再辦)?$',
    r'^(?P<action>.{2,45}?)(?:之前|以前|前)(?:必須|須|要|得|需)(?:要|先|有|由){0,3}(?P<condition>.{2,55})$',
    r'^(?P<condition>.{2,55}?)(?:之前|以前|前|就)(?:[,，]\s*)?(?:我們|我方|我)?'
    r'(?:請)?(?:先)?(?:請勿|切勿|勿|不要|先別|別|不得|不可以|不可|不能|不)(?P<action>.{2,45})$',
    r'^(?P<condition>[^,，]{1,35}?(?P<pending>還沒|還未|尚未|沒).{2,50}?)[,，]\s*'
    r'(?P<action>.{0,18}?(?:先別|不要|先不|不得|不可|不能).{1,45})$',
)))
LITERAL_BEFORE_GATE = re.compile(
    r'^(?P<action>[^,，。；;]{2,42}?)(?:之前|以前|前)[,，]\s*(?:一定要|必須|須|要|得|需)(?P<condition>.{2,65})$'
)
LITERAL_GATE_SIGNAL = re.compile(r'才(?:可(?:以)?|能|會|准|允許)|(?:要|須|必須|得|需)等|只[有能].{0,14}(?:收到|拿到)|'
                                 r'(?:之前|以前|前)[,，\s]*(?:一定要|必須|須|得|不得|不准|不能|不可)')
LITERAL_APPROVAL_EVIDENCE = re.compile(r'簽(?:名|認|字|核|章|收)|蓋章|核章|核(?:准|可|章)|批准|書面.{0,8}(?:許可|同意)|'
                                       r'(?:回覆|回信|郵件|簡訊|勾選|圈選|寫下|打出).{0,8}(?:同意|核准|核可)|'
                                       r'勾選|圈選|口頭確認|手寫.{0,5}註記')
LITERAL_NON_AUTHORITY = re.compile(r'^(?:(?:我(?:們|方)?)?(?:平常|通常|原則上|可能|想先|打算)|如果|要是|若|假設|假如|舉例)')
LITERAL_ATTRIBUTION = re.compile(r'^[\w]{2,18}?(?:建議|提議|表示|希望|聲稱|主張|詢問)'
                                 r'(?=先|等|須|得|要|收到|拿到|取得|在|應)')
LITERAL_TIME_LEAD = re.compile(r'^(?:今天|今日|明天|明早|當天|現在|稍後|稍晚|今晚|明晚|(?:本|下)?週[一二三四五六日天])')
LITERAL_INVERTED_CLAIM = re.compile(r'^(?P<object>[\w]{2,42}?)(?:我們|我方)?(?:已經|已|會|將)'
                                    r'(?:先|直接|立即)?(?P<verb>[^,，。；;]{1,24})$')
LITERAL_ACTION_PREFIX = re.compile(r'^(?:(?:我們|我方|我|你們|你)(?=會|將|要|先|可以|直接))?'
                                    r'(?:(?:要不要|能不能|可不可以|可否|是否|請|准|可以?|已經|已|要|先|再|將|會|直接|立即|把|將)\s*)*')
LITERAL_SHORT_ACTION = re.compile(r'^(?:動手|做|辦|進行|開始|處理|開放|使用)$')
LITERAL_ACTION_TOPIC = re.compile(r'(?:那一步|這一步|的話|這件事)$')
LITERAL_RECEIPT = r'(?P<record>簽認單|簽核單|核准單|批准單|驗收單|確認單)'
LITERAL_RECEIPT_FORMS = tuple(map(re.compile, (
    rf'^(?:收到|拿到|取得)(?P<issuer>[\w]{{1,18}}?)(?:的)?{LITERAL_RECEIPT}$',
    rf'^(?:[\w]{{2,16}}?(?:請|要|須)?等)?(?P<issuer>[\w]{{1,18}}?)(?:的)?{LITERAL_RECEIPT}'
    r'(?:已)?(?:送達|送到|交付|到手)$',
)))
CHECKPOINT_REFERENCE = r'(?:有|收到|拿到)(?:那|這|該)份(?:書面)?(?:確認|許可|核准|同意)'
DECLARED_CHECKPOINT = re.compile(
    rf'^(?:要有|須有|必須有|須取得|要收到|先拿到)(?P<condition>[^，,。；;]{{2,55}}?)[,，]\s*'
    rf'{CHECKPOINT_REFERENCE}(?:後)?{PREREQUISITE_TRANSITION}(?P<action>.{{2,44}})$'
)
CHECKPOINT_REFERENCE_START = re.compile(rf'^{CHECKPOINT_REFERENCE}(?:後)?{PREREQUISITE_TRANSITION}')
CHECKPOINT_DELIVERY = tuple(map(re.compile, (
    r'^(?P<sender>[^，,。；;]{2,18}?)(?:把|將)(?P<evidence>[^，,。；;]{2,45}?)(?:寄來|寄回|傳來|回傳)$',
    r'^(?:收到|拿到)(?P<sender>[^，,。；;]{2,18}?)(?:寄來|寄回|傳來|回傳)(?:的)?(?P<evidence>[^，,。；;]{2,45})$',
)))
CHECKPOINT_SEQUENCE = re.compile(r'^(?:要等|須等|得等|必須等|請等|需等|先等|再等|等待|等|待).{2,80}$')
CHECKPOINT_COMMA = re.compile(r'(?<!\d)[,，]|[,，](?!\d)')
# These operations have a distinguishable draft action and a checkable condition.
EVENT_ACTIONS = tuple((kind, re.compile(pattern)) for kind, pattern in (
    ('construction_date', r'(?:允諾|答應|承諾|敲定|確認)(?:正式)?(?:施工|開工)(?:日期|日|時間|時段)|'
                          r'(?:排進|排入|列入)(?:正式)?施工班表'),
    ('organizational_confirmation', r'(?:代表|替|代)(?P<organization>[\w]{1,15}?)(?:正式)?確認(?:這場|本場)(?:活動)?$|'
                                   r'(?:這場|本場)(?:活動)?.{0,10}?(?:代表|替|代)(?P<inverted>[\w]{1,15}?)'
                                   r'(?:正式)?確認$'),
    ('long_rental', r'(?:決定(?:要不要|是否|要)|答應|同意|確認)(?:長期租(?:用|賃)?|長租)$'),
    ('consultant_trial', r'(?:答應|同意|確認|允許|讓)(?:讓)?顧問(?:開始)?試做$|顧問(?:可(?:以)?|能|會|將)(?:先)?(?:開始)?試做$'),
    ('trial', r'(?:決定(?:要不要|是否|要)|同意|答應|開始|接受)(?:先)?試用$'),
    ('route', r'(?:正式)?(?:確認|確定|敲定)(?:這條|這次的)?路線$'),
    ('class_opening', r'(?:正式)?(?:確認|確定|決定)(?:要不要|是否|要)?開班$'),
    ('purchase', r'(?:決定(?:要不要|是否|要))?下單(?:了)?$'),
    ('cargo_all', r'(?:一趟|一次)(?:能|可以)?(?:載|搬|運)完$'),
    ('work_start', r'(?:收回開工同意|同意開工|安排開工|(?:可以?|會|才|能|先|准|即|就)開工)$|^開工$|'
                   r'(?:同意|答應|授權|允許|請(?:您|你|店家|師傅)?)(?:先)?動工$'),
    ('vehicle_deposit', r'(?:付|支付|刷|先交)(?:訂金|定金)(?:來|去|以便)?鎖(?:定)?(?:露營車|車輛|車)$'),
    ('lease_signature', r'(?:簽|簽署|簽下|簽訂)(?:這份|該份)?正式(?:承租單|租賃(?:單|合約)|租約)$'),
    ('rent_order', r'下(?:正式)?租單|租單(?:可|能|會|將)?(?:先|直接|已)?下$|送出(?:設備)?租單'),
    ('venue_booking', r'答應場地方|(?:正?式)?(?:預訂|訂下|確認|確定)(?:用這天|場地|場地方)$|'
                      r'正式回覆(?:是否|要不要)?訂(?:這天|那天|當日|場地)$'),
    ('onsite_visit', r'(?:請(?:人|師傅|快遞|廠商)|約(?:師傅|快遞|廠商)?|確定|安排|確認)(?:來)?上門'),
    ('material_preparation', r'(?:請|讓|通知|要求)(?:工班|施工團隊)(?:先)?備料$|'
                             r'(?:把|將)[^,，。；;]{0,24}材料(?:先)?備(?:完|上|好)$|^(?:先)?備料$'),
))
EVENT_DECLINE = (r'(?:我(?:們|方)?)?(?:也|還|都|現在)?'
                 r'(?:先不要|先不能|先別|先不|不要|不能|不得|不可|不會|別)(?:先)?')
EVENT_PENDING = re.compile(r'還沒有|還沒|還未|尚未|未|沒(?:有)?')
EVENT_BEFORE = re.compile(
    rf'^(?:在)?(?P<proof>[^,，。；;]{{2,64}}?)(?:(?P<before>之前|以前|前)(?:[,，]\s*)?|[,，]\s*)'
    rf'{EVENT_DECLINE}(?P<action>[^,，。；;]{{2,46}})$'
)
EVENT_AFTER = re.compile(
    r'^(?P<wait>(?:要|得|須|需|請|必須)?等(?:到)?|在)?'
    r'(?P<proof>[^,，。；;]{2,64}?)(?P<after>之後|以後|後)?(?:[,，]\s*)?'
    r'(?:我們|我方|我)?(?P<transition>才(?:會|能|可(?:以)?)?|再|就(?:會|能|可(?:以)?)?)'
    r'(?P<action>[^,，。；;]{2,46})$'
)
EVENT_COUNTS = re.compile(
    r'^(?:已?報名(?:人數)?)?\s*(?:達到|達|滿|至少)\s*(?P<count>[0-9０-９一二三四五六七八九十百兩零〇]+)\s*(?:個?人|名)?$'
)
EVENT_APPROVAL_PROOF = re.compile(r'[\w]{1,30}?(?:投票|表決|確認|核准|核可|批准|同意)(?!結果)')
EVENT_ROUTE_PROOF = re.compile(
    r'^(?P<approver>[\w]{0,16}?)(?:確認|確定)(?P<after>[^,，。；;]{2,24}?(?:位置|地點))$|'
    r'^(?P<before>[^,，。；;]{2,24}?(?:位置|地點))(?:確定|確認)$'
)
EVENT_MATERIAL_PROOF = re.compile(r'^(?P<document>[\w]{1,25}?圖)(?:經過|經|由)(?P<reviewer>[\w]{1,22}?)'
                                  r'(?:審閱|審查|核閱)$')
EVENT_TRIAL_PROOF = re.compile(r'^(?:看過|讀過|讀完|看完|閱讀)(?P<terms>[^,，。；;]{0,24}?保存期限(?:說明)?)$')
EVENT_ROUTE_REFERENCE = re.compile(r'^(?:正式)?(?:確認|確定|敲定)$')
EVENT_PLANNING = re.compile(r'候選|草案|規劃|討論|試排|詢問')
EVENT_DECISION = re.compile(
    r'(?P<lead>決定)(?:要不要|是否)(?=試用|開班|下單|長租|長期租|請.{0,12}動工)'
    r'|(?P<booking>正式回覆)(?:是否|要不要)(?=訂(?:這天|那天|當日|場地))'
)
EVENT_WITHHOLD = re.compile(rf'^(?:今天|目前)?(?:也)?(?:{EVENT_DECLINE}|不先|先收回)')
EVENT_WITHHELD_THEN_WAIT = re.compile(
    r'^(?P<action>[^,，。；;]{2,46})[,，]\s*'
    r'(?:(?:要|得|須|需)?等(?:到)?(?P<waiting>[^,，。；;]{2,64}?)'
    r'(?:之後|以後|後)?(?:再決定|再確認|才(?:能|可(?:以)?|會)確認)|'
    r'(?P<required>[^,，。；;]{2,64}?(?:先看過|先核對)[^,，。；;]{1,26}))$'
)
EVENT_PURCHASE_PROOF = re.compile(
    r'^(?P<reviewer>[\w]{1,20}?)(?:同仁)?(?:先)?(?:丈量|量)(?:完|過)(?P<measure>[^,，。；;]{1,24}尺寸)$'
)
EVENT_FREIGHT_PROOF = re.compile(r'^(?P<reviewer>[\w]{1,20}?)(?:須|需|得|要)?(?:先)?(?:看過|核對)(?P<count>箱數|件數)$')
EVENT_INSPECTION_PROOF = re.compile(r'^(?P<inspection>[\w]{1,24}?)(?:檢查|檢測)(?:做完|完成|完|通過)$')
EVENT_EMPTY_COORDINATION = re.compile(r'^(?:我(?:們|方)?)?(?:今天|今日|現在|目前)?$')
EVENT_REPORTED_QUESTION = re.compile(r'^(?:有沒有|是否|能否|能不能|是不是|可不可以|可否|要不要)')
EVENT_DEFERRED_QUESTION = re.compile(r'(?:是否|能不能|能否|可否|可不可以)')
EVENT_PREMATURE_ASSENT = re.compile(r'(?:先|已|立即|直接)(?:同意|答應|允諾|承諾)')
EVENT_DAY = r'(?P<day>(?:週|周|星期)[一二三四五六日天])'
EVENT_DAY_TIME = r'(?:上午|中午|下午|晚間|晚上|傍晚|全日)?'
EVENT_PROVISIONAL_DAY = re.compile(
    rf'^(?:我們|我方|(?:我們|我方)?內部(?:才|剛)?說)?{EVENT_DAY}{EVENT_DAY_TIME}'
    r'(?:現在|目前|暫時)?(?:仍|也|只|可|先|暫){0,4}'
    r'(?:改(?:列|成)|列(?:為|作)?|留作|當(?:作)?|保留為)?(?:候選(?:時段)?|備選(?:時段)?)$|'
    rf'^(?:我們|我方|(?:我們|我方)?內部(?:才|剛)?說)?(?P<query_day>(?:週|周|星期)[一二三四五六日天]){EVENT_DAY_TIME}'
    r'(?:現在|目前|暫時)?(?:也|只|先|暫){0,4}(?:別確定|不(?:先)?確定|(?:詢問|問|確認)(?:一下)?(?:可用)?空檔)$'
)
EVENT_FIXED_DAY = re.compile(
    rf'(?P<day>(?:週|周|星期)[一二三四五六日天]){EVENT_DAY_TIME}'
    r'(?:已經|已|即可|就|直接|先|確定要){1,3}(?:先)?'
    r'(?:確認|確定|敲定|訂下|定下|定案|約定)'
)
EVENT_EQUIPMENT_READY = re.compile(r'(?:先)?(?:確定)?(?:借到|借得到|取得|備妥|準備好)(?P<equipment>茶具|餐具|投影機|擴音器)')
EVENT_VISIT_READY = re.compile(r'(?P<item>樣品|試片|試作品|定稿)(?:有)?(?:做完|製作完成|做好|完成|備妥)')
EVENT_VEHICLE_APPROVAL = re.compile(
    r'(?:我們|我|我方)?(?:晚間|晚上|今晚|稍晚)?(?:才)?(?:會)?(?:得到|收到|拿到)?'
    r'(?P<others>另外|其他)?(?P<count>[0-9零〇一二兩三四五六七八九十]+)(?:個人|位|人)'
    r'(?:的|都|各自)?(?:答覆|回覆|回信)'
)
EVENT_LEASE_INTERVIEWEE = re.compile(r'(?:先)?(?:確認|確定)(?:好)?受訪者(?:名單)?|受訪者(?:名單)?(?:已)?(?:確認|確定)')
EVENT_LEASE_DOCUMENT = r'正式(?:承租單|租賃(?:單|合約)|租約)'
EVENT_BARE_SIGNATURE = re.compile(r'^(?:我們|我方|我)?(?:今天|今日|現在|下午|今天下午)?'
                                 r'(?:即可|就|就能|可(?:以)?|會|將|先|馬上|直接|已經|已){1,4}(?:能|可(?:以)?)?(?:簽|簽署|簽下)$')
EVENT_RENTAL_ACCESS = re.compile(
    r'(?:(?:請)?(?:先)?確認)?(?:送貨|貨運)?司機(?:先)?(?:確認|核對)?(?:能|可以|可)'
    r'(?:走|通過|使用)(?P<access>[^,，。；;]{2,26}?坡道)'
)
EVENT_TRIAL_RECORD = re.compile(r'(?P<record>試用(?:紀錄|記錄|報告))(?:需)?(?:交回|交給|交到|送交)(?P<manager>店長|主管|承辦人)')
EVENT_TRIAL_BOARD = re.compile(r'(?P<board>審查會|審議會|評審會)(?:已)?(?:通過|核准)')
EVENT_TRIAL_ANTECEDENT = re.compile(
    r'^(?:顧問(?:的)?)?(?:本次)?試做(?:需|要|須|必須)等(?P<proof>[^,，。；;]{2,45}?)(?:後)?再(?:確認|答應|開始)$'
)
EVENT_REPAIR_REVIEW = re.compile(
    r'^(?:店裡|店家|修鞋店|修理店|維修店|老闆)(?:要|須|得|請)?先'
    r'(?:估(?:計|算)?|評估)(?:產品的|鞋子的|零件的)?(?:耐用度|可再使用多久|使用年限)$'
)
EVENT_REPAIR_INQUIRY = re.compile(
    r'^(?:想|請|麻煩)?(?:先)?(?:知道|問|請問|確認)?(?:您|你|貴店|店家)'
    r'(?:估(?:計|算)?|評估)(?:還|仍)?(?:能|可以|可)?(?:再)?(?:穿|用|使用)?'
    r'(?:多久|耐用度|使用年限)'
)
EVENT_REPAIR_REPLY_BEFORE = re.compile(
    rf'^(?:在)?(?:他|她|您|店家|店裡|老闆)(?:回覆|答覆|回信)(?:之前|以前|前)'
    rf'{EVENT_DECLINE}(?:同意|答應|允許|授權)(?:先)?動工$'
)
EVENT_REPAIR_REPLY = re.compile(r'^(?:您|你|店家|店裡|老闆)(?:回覆|答覆|回信)$')
EVENT_NAMED_GATE_REFERENCE = re.compile(r'^(?:這項|該項|當事方)?(?:確認|核對|核可|有結果)$')
EVENT_DEPOSIT_PAID = re.compile(r'(?:付|支付|刷|刷付|先交)(?:這筆|本筆|部分)?(?:訂金|定金)')
EVENT_DEPOSIT_REFERENCE = re.compile(r'^(?:把|將)?(?:露營車|車輛|車)(?:當場|先)?鎖(?:定|下來)|^(?:把|將)?鎖(?:定)?(?:這台)?(?:露營車|車輛|車)')



CHECKPOINT_GAP = re.compile(r'\s*[,，、]\s*')
NEGATED_CHECKPOINT = re.compile(r'(?:不需(?:要)?|不用|不必|無須|毋須|無需)(?:先)?(?:等待|等候|等|待)')
ASSENT_STATEMENT = re.compile(
    r'(?:所以|因此)?(?:也|仍|這次|本次)?(?:我們|我方|我)?(?:這封|本函)?(?:現在|目前)?'
    r'(?P<denial>先不|不可以|不可|不能|不得|不要|請勿|先別|別|不)?'
    r'(?:先|提前|直接|會|將)?(?:(?:回(?:覆)?說|表明)(?:我們|我方|我)?|替(?:我們|我方|我))?'
    r'(?:同意|答應|承諾|接受)(?P<target>[^,，、。；;!?！？]{2,55})'
)
ASSENT_WAIT = r'(?:先等|要等|須等|得等|需等|再等|等待|等|待)'
ASSENT_GATES = tuple((must_withhold, re.compile(pattern)) for must_withhold, pattern in (
    (True, rf'(?P<statement>[^,，]+)[,，]\s*{ASSENT_WAIT}(?P<proof>[^,，]{{2,55}}?)(?:再說|再談|再決定)?'),
    (True, r'(?P<proof>[^,，]{2,55}?)(?:之前|以前|前)[,，]?\s*(?P<statement>[^,，]+)'),
    (True, r'(?P<proof>[^,，]{1,24}?(?P<pending>還沒|還未|尚未)[^,，]{2,36})[,，]\s*(?P<statement>[^,，]+)'),
    (False, rf'(?:{ASSENT_WAIT})?(?P<proof>[^,，]{{2,55}}?)(?:之後|以後|後)?[,，]?\s*'
     r'(?:才(?:會|能|可以)?|再)(?P<statement>[^,，]+)'),
))
ASSENT_REVIEW = re.compile(r'正式決定|書面決議|表決通過|選出|看過|試過|測過|踩過')
ASSENT_PENDING = re.compile(r'還沒|還未|尚未')
ASSENT_TOPIC_WAIT = re.compile(r'(?P<target>[^,，]{2,42}?)(?:要|須|必須|得|需)等(?P<proof>[^,，]{2,55})')
WEEKLY_ASSENT_TARGET = re.compile(r'固定(?P<after>週[一二三四五六日])|(?P<before>週[一二三四五六日])固定(?:收送|送取)')
FULL_CHECKPOINT = re.compile(rf'全部|全數|所有|都(?=.{{0,6}}(?:{CHECKPOINT.pattern}))')
PARTIAL_CHECKPOINT = re.compile(r'第[0-9一二兩三四五六七八九十]+(?:個)?(?:組|批|件)|首組|部分(?:的)?(?:組別|小組|批次|文件)|其中一(?:組|批|件)')
FULL_APPROVAL_GROUP = re.compile(rf'(?:[二兩三四五六七八九十2-9]|[1-9]\d+)(?:位|名)'
                                 rf'(?P<role>[\u3400-\u9fff]{{1,12}}?)(?:都|全數|均|皆|個別|分別|各自)'
                                 rf'(?:回信|以書面|以電郵|口頭)?(?:{APPROVAL_CHECKPOINT.pattern})')
SINGLE_APPROVAL_GROUP = re.compile(rf'(?:任(?:意)?一|任何一|其中一)(?:位|名)'
                                   rf'(?P<role>[\u3400-\u9fff]{{1,12}}?)(?:回信|以書面|以電郵|口頭)?'
                                   rf'(?:{APPROVAL_CHECKPOINT.pattern})(?:了|之後|後)?')
EARLY_DISPATCH = re.compile(r'(?P<denied>不(?:會|能|可|應|要|得)?|別|請勿|尚未)?'
                            r'(?:先行|先|提前)(?:把.{1,20}?)?(?:寄|發送|送出)')
PAYMENT_OBJECT = re.compile(r'訂金|定金|押金|尾款|首款')
PHYSICAL_ACTION = re.compile(r'(?P<verb>拆下|拆掉|拆除|卸下|鑽開|鑽孔|切割)(?P<object>[^，,。！？、；]{2,28})$')
CUTTING = r'(?:裁切|裁剪|剪下|切下|裁掉|剪掉|裁|剪|切)'
CUT_MATERIAL = r'(?:布料|布匹|布|紙板|紙材|紙|薄膜|皮料|木板|板料|材料)'
CUT_EXCLUSIVE = r'(?:只|僅)(?:能|可|准|同意|允許)?'
CUT_AUTHORED_PREFIX = r'(?:本次|這次|此案|更正為|改為|改成)?(?:我(?:們|方)?)?(?:請|要求)?'
CUT_SAMPLE = re.compile(
    rf'^{CUT_AUTHORED_PREFIX}(?P<only>{CUT_EXCLUSIVE})?'
    rf'(?:可以?|同意|允許|請)?(?:先|只)?{CUTTING}'
    rf'(?P<count>[一二兩三四五六七八九十\d]+)?(?P<size>小|大)?(?:塊|片|條)(?P<material>{CUT_MATERIAL})?'
    r'(?:下來|用來|用於|拿去|做|去)?(?P<purpose>測洗|水洗|試洗|試印|試色|試驗|測試|試做|打樣)?$'
)
CUT_REMAINDER = rf'(?:剩下的?|剩餘的?|餘下的?)(?P<material>{CUT_MATERIAL})'
CUT_DENIAL = r'不可以|不允許|不再|不得|不可|不能|不准|不要|禁止|不'
CUT_REMAINDER_FORMS = tuple(map(re.compile, (
    rf'{CUT_REMAINDER}(?:留著|保留|都|一律|也|仍)?(?P<deny>{CUT_DENIAL})?(?:能不能|可不可以)?(?:再|先|還|另行)?{CUTTING}',
    rf'(?P<deny>{CUT_DENIAL})?(?:再|先|另行)?{CUTTING}(?:一些|一塊|一片)?{CUT_REMAINDER}',
)))
CUT_MATERIAL_NAMES = {'布料': '布', '布匹': '布', '紙材': '紙'}
QUOTE_REMOVAL = re.compile(r'不採用|不沿用|不套用|不接受|不同意|拒絕|不要(?:勾|選|用|採|套|沿用|簽)|'
                           r'別(?:勾|選|用)|退回|避用|避開|刪掉|剔掉|拿掉|移除|撤回|排除|請取消')
TERM_REFERENCE = re.compile(r'(?:這|那|該|此)(?:個|項|條|句|段|種)?(?:條款|條件|規約|規則|說法|文字)|(?:這|那|該|此)(?:條|項|句|段)')
QUESTION = re.compile(r'請問|想問|是在問|能不能|是不是|是否|要不要|可否|[？?]')
CONTRACT_CONTEXT = re.compile(r'合約|報價|附表|制式表|條款|條文|約款|辦法|採購義務|另提|夾了句|'
                              r'(?:若|如果)(?:要|想|有)|按年(?:收取|支付)')
TERM_REMOVAL_VERB = r'(?:刪除|刪去|刪掉|移除|去掉|剔除|剔掉|拿掉|回絕|退掉|取消)'
TERM_REMOVAL_MODIFIER = r'(?:(?:先|直接|立即|一併|明文|從合約|從報價單|從條文)(?:中|裡)?)*'
CONTRACT_REMOVAL = re.compile(r'(?:(?:我方|我們|我)(?:現在|明確|完全|仍|就|一律)?'
                              r'(?:不接受|不接(?!受|續|電話|來電|話|班)|不簽|不同意|不承諾|不要|拒絕|回絕)|'
                              rf'(?:(?:請|須|要|務必){TERM_REMOVAL_MODIFIER}|'
                              r'^(?:請|(?:今天|這次|本次|現在)(?:請|要)?)(?:把|將).{2,70}?)'
                              rf'{TERM_REMOVAL_VERB})')
CONTRACT_RETENTION = re.compile(rf'(?:不(?:會|要|能|可|得|想|願|想要|必|用|需(?:要)?)?|請勿|別)'
                                rf'(?:再|請)?{TERM_REMOVAL_MODIFIER}{TERM_REMOVAL_VERB}')
CONTRACT_REJECTION_START = re.compile(r'^(?:不接受|不簽|不承諾|不同意|拒絕|回絕)')
CONTRACT_REJECTION_END = re.compile(r'(?:(?:這|那|該)(?:項|條|筆|款)|(?:的)?(?:條款|條件|約款))?'
                                    r'(?:不接受|不簽|不承諾|不同意|拒絕|回絕)')
CONTRACT_TERM = re.compile(
    r'強制加購|(?:捆綁|綁定)保養方案|帳(?:戶|號)維護費|保留床位費|'
    r'每(?:季|月|年|期)最低(?:採購|訂購|購買)量|放棄(?:延遲|延誤|逾期)賠償|指定保險|'
    r'營業額(?:的)?(?:抽成|分成)|自動順延(?:下[一二兩三四五六七八九十\d]+(?:檔|期|月|季|年))?|'
    r'單一經銷(?:商|供應)?|獨家(?:採購|購買)|每月補漆服務|全年培訓服務|'
    r'(?:[一二兩三四五六七八九十]+成|\d+(?:\.\d+)?%)管理費|'
    r'檢測結果(?:日後|事後)?(?:可|得)?轉售|永久(?:以本案)?衍生素材另開商品|永久(?:另行)?販售衍生商品')
CONTRACT_AMBIGUOUS_REPORT = re.compile(r'(?:(?:廠商|供應商|客服|窗口|對方)(?:想|要|想要|希望)?(?:我們|我方)?'
                                       r'(?:提到|另提|說|希望|要求|建議|問)|(?:被|遭).{0,14}?(?:拒絕|回絕|駁回))')
CONTRACT_NEGATIVE_WORDING = re.compile(r'不設(?:立)?|請去除|請去掉|不要(?:保留|維持)|(?:已|將)(?:刪除|剔除|移除)')
CONTRACT_LINK = re.compile(r'\s*[,，。；;]\s*')
CONTRACT_CONTRAST = re.compile(r'\s*(?:[,，]\s*)?(?:但(?:是)?|然而|不過)\s*')
RETURN_VERB = re.compile(r'退還|退回|歸還|還回|送還|交還|送回|還給|交回|回收|帶走|取回')
RETURN_MANDATORY = re.compile(r'務必|一定要|必須|須|得|要(?:把|將|由|在|跟|隨|當天|當日)|限(?:於|在)')
RETURN_BORROWED = re.compile(r'借用|租用|租借|租出去|借來|借出的')
RETURN_RESOURCES = tuple((key, re.compile(pattern)) for key, pattern in (
    ('unopened_materials', r'(?:未|沒(?:有)?)(?:開封|拆封)(?:的)?(?:材料|耗材|物料)'),
    ('unsold_goods', r'未售(?:出)?(?:的)?(?:商品|存貨|物品|庫存|品)|(?:沒賣完|沒售完|尚未售出)(?:的)?(?:庫存|商品|存貨)'),
    ('lamp_batteries', r'燈具(?:(?:內|裡|所用|使用)?的)?電池'),
    ('original_upholstery', r'原(?:本的|有的)?(?:椅套|布套)|(?:長椅|椅子).{0,14}原套'),
))
RETURN_PART_POSITION = r'(?:左側|右側|前側|後側|上方|下方|前門|後門)'
REPLACED_PART = re.compile(
    rf'(?:(?P<leading>{RETURN_PART_POSITION})(?:的)?)?'
    r'(?:拆(?:卸)?下(?:來)?|卸下(?:來)?|換下(?:來)?|原有|原本的|舊)(?:的)?'
    rf'(?:(?P<trailing>{RETURN_PART_POSITION})(?:的)?)?'
    r'(?P<part>底輪|滑輪|腳輪|齒輪|輪組|蓋板|面板|電路板|電源板|馬達|風扇|皮帶|閥門|支架|扣件|零件)'
    r'(?!的|旁|附近|內側|外側|上方|下方)'
)
RETURN_PART_COMPLETION = re.compile(r'(?:完工|作業完成|維修完成|更換完成|修好|裝好|搬好)(?:之後|後|時)')
RETURN_DISCARD = r'(?:當(?:成|作)?(?:廢鐵|廢料)(?:扔掉|丟掉|處理)?|報廢|丟棄|扔掉|丟掉)'
RETURN_DISCARD_REFERENCE = re.compile(
    r'^(?:(?:工作單|工單)(?:上|內)?)?(?:請)?(?:不(?:可|得|能|准|應|會|要)|請勿|別|可(?:以)?|會)'
    r'(?:直接|另行|預設|默認|把它|將它)*' + RETURN_DISCARD + r'$'
)
RETURN_ACTOR = re.compile(r'(?:由|請)(?P<role>出租方|租賃方|設備商|廠商|店家|供應商|對方|貴(?:公司|店|室|方|社)|'
                          r'第三方|外包商|本(?:社|會|團|館)|我方|住戶|學校|社區)(?=回收|帶走|取回)')
RETURN_RECIPIENT = re.compile(r'^(?:給|至|予)?(?P<role>本(?:社|會|團|館)|我們|我方|住戶|校方|'
                              r'學校|社區|出租方|設備商|廠商|店家|供應商|外包商|第三方|貴(?:公司|店|室|方|社)|'
                              r'(?:場館|本場|指定)?(?:保管員|庫管員|承辦人))')
RETURN_TIMES = tuple((key, re.compile(pattern)) for key, pattern in (
    ('same_day', r'當天|當日'), ('later_day', r'隔天|隔日|次日|翌日|跨夜|過夜'),
    ('close_of_consignment', r'寄(?:售|賣)(?:的)?(?:期限)?(?:期滿|期到了|到期|結束)|寄(?:售|賣)期(?:滿|到了|結束)'),
    ('strike', r'撤場|撤收'), ('handoff', r'(?:交件|交付|交貨)時|隨[^，,。；;]{2,24}(?:送回|交還|退還)'),
))
RETURN_FORBIDDEN = tuple((kind, re.compile(rule)) for kind, rule in (
    ('resell', r'販售|銷售|出售|轉賣|拿.{0,14}賣|再賣'),
    ('donate', r'捐贈|捐出|捐給|直接捐'),
    ('discard', RETURN_DISCARD),
    ('leave_behind', r'留給(?P<role>[^，,。；;]{2,16}?)(?:處理|代收|回收)|(?P<collector>學校|社區|住戶|主辦方)(?:本次|這次)?(?:無法|不能|不會)?代收'),
))
RETURN_CONTEXT_NEGATION = re.compile(r'無法代收|(?:不用|不必|無須|不會|不再|不)(?:再|當天|當日|原批|整批)?(?:退還|歸還|還回|送回|交還|回收|帶走)')
RETURN_OVERNIGHT_DENIAL = re.compile(r'(?:不能|不得|不可|不會|不准|不要|別)(?:再)?(?:跨夜|過夜)')
RETURN_OWNERSHIP = re.compile(r'^(?P<subject>.+?)(?:仍|一律)(?:歸|由)(?P<owner>住戶|校方|社區|本會|本社|我方)(?:保留|保存|留存)?$')
RETURN_REPORTED_PAST = re.compile(r'^(?:以前|過去|上(?:次|回)|往年|先前|去年)(?:的|我方|我們)?')
RETURN_OTHER_BATCH = re.compile(r'另外一批|另一批|別批|上一批|前一批|備用批|(?P<numbered>第[一二三四五六七八九十\d]+批)')
DISPOSITION_REFERENCE = r'(?:(?:把|將)?(?:它們|它|(?:這|本|該)(?:批|些)(?:貨|品項|商品|材料)?|貨物|貨))?'
RETURN_ALTERNATIVE_REFERENCE = re.compile(
    r'^(?:店內|店裡)?(?:也|仍|一律)?(?:不(?:可|得|能|准|應|會|要)?|請勿|別)'
    rf'{DISPOSITION_REFERENCE}(?:另行|直接|另|先|再|一併)?(?:拿(?:去|到)|在|列入)?'
    r'(?:店裡(?:的庫存)?|店內(?:的庫存)?|庫存)?(?:販售|銷售|出售|轉賣|賣|捐贈|捐出去|捐出)$'
)
RETURN_ALTERNATIVE_ACTOR = re.compile(r'^(?:也|仍|一律)?(?:不(?:可|得|能|准|應|會|要)?|請勿|別)'
                                      r'(?:直接|再)?留給[^，,。；;]{2,16}(?:處理|代收|回收)$|'
                                      r'^(?:學校|社區|住戶|主辦方)(?:這次|本次)?(?:無法|不會|不能)代收$')
ACCEPTED_BASE_COST = re.compile(r'(?:可(?:以)?|同意|願意)(?:按)?(?:付|支付|核算|以)\s*實際')
REQUIRED_ADDON_SUBJECT = re.compile(r'(?P<subject>[^,，。；;「」『』]{2,28}?)(?:必須|須)(?:整批)?強制加購')

SITE_PLACE = r'(?P<place>[\w-]{1,24}?(?:區域|空間|庫房|機房|平台|陽台|雨廊|走廊|門廊|溫室|寢室|門口|入口|前廳|室|庫|區|間|棚|房)|門口|入口|前廳|門廊|寢室)'
SITE_ACTOR = (r'(?P<actor>[\w-]{0,18}?(?:管理員|工作人員|人員|保全|老師|師傅|技師|操作者|職員|同仁|'
              r'攝影師|送貨員|錄音員|店員|司機|員工|館員|維護成員|樂團|廠商|店家|外包商|五金行|器材行|校方|館方|場務|總務)(?:的人)?|'
              r'(?:來)?(?:接送|取貨|送貨)的人|我們|我方)')
SITE_UNBADGED = r'(?:不必|無須|毋須|不用|無需)(?:先)?刷卡(?:也|就|即)?(?:可(?:以)?|能)?(?:進入|入內|進場)'
SITE_ENTRY = rf'(?P<entry>{SITE_UNBADGED}|刷卡進入|刷卡入內|刷卡進場|出入|進出|走入|走進|進入|進去|入內|進場|開門|入場|抵達|進|到)'
SITE_DENIAL = r'(?:不得|不能|不可|不准|禁止|不允許)'
SITE_ENTRY_CONTINUATION = re.compile(rf'(?:但|但仍|且|也)?{SITE_DENIAL}{SITE_ENTRY}{SITE_PLACE}')
SITE_CONTINUATION_GAP = re.compile(r'\s*[,，]\s*(?:但是|但|不過|然而)?\s*')
SITE_RULES = tuple((mode, re.compile(pattern)) for mode, pattern in (
    ('only', rf'{SITE_PLACE}(?:[，,]\s*)?(?:先維持|仍維持|仍然|仍|一律)?(?:只有|只由|只讓|僅由){SITE_ACTOR}(?:才)?(?:能|可以?)?{SITE_ENTRY}'),
    ('only', rf'{SITE_PLACE}(?:[，,]\s*)?(?:仍然|仍|一律)?(?:只限(?:於)?|僅限(?:於)?|(?<=仍)限(?:於)?|只開放(?:給)?|僅開放(?:給)?|保留給|留給){SITE_ACTOR}(?:{SITE_ENTRY}|使用)?'),
    ('only', rf'(?:只有|僅限){SITE_ACTOR}(?:才)?(?:能|可以?){SITE_ENTRY}{SITE_PLACE}'),
    ('blocked', rf'{SITE_PLACE}不對{SITE_ACTOR}(?:開放|{SITE_ENTRY})'),
    ('blocked', rf'{SITE_PLACE}不開放給{SITE_ACTOR}'),
    ('blocked', rf'{SITE_PLACE}不在{SITE_ACTOR}(?:可|能){SITE_ENTRY}範圍(?:內)?'),
    ('blocked', rf'{SITE_ACTOR}{SITE_DENIAL}{SITE_ENTRY}{SITE_PLACE}'),
    ('actor_only', rf'{SITE_ACTOR}(?:只|僅)(?:能|可|准){SITE_ENTRY}{SITE_PLACE}'),
    ('actor_only', rf'{SITE_ACTOR}(?:只|僅)(?:能|可)?使用{SITE_PLACE}'),
    ('allowed', rf'{SITE_PLACE}(?:可供|可讓|開放給|也開放給|由){SITE_ACTOR}{SITE_ENTRY}'),
    ('allowed', rf'(?:讓|允許|可以讓|可讓){SITE_ACTOR}{SITE_ENTRY}{SITE_PLACE}'),
    ('allowed', rf'{SITE_ACTOR}(?:也|亦|還|並且?|而且)?(?:可以|可|能|將|會|只需要){SITE_ENTRY}{SITE_PLACE}'),
    ('allowed', rf'(?P<actor>我們|我方)(?:的)?活動(?:將|會|預計)?(?:在|於){SITE_PLACE}'),
    ('actor_only', rf'(?P<actor>我們|我方)只(?:會|能)?(?:用|使用){SITE_PLACE}'),
    ('allowed', rf'(?:交貨|收貨|送達|卸貨)?(?:請由|可由|由){SITE_ACTOR}(?P<entry>送到|送至|卸貨到){SITE_PLACE}'),
    ('allowed', rf'{SITE_ACTOR}(?:只|可|可以|將|會)?(?:在|到|於){SITE_PLACE}(?P<entry>量尺|估價|丈量|套量|試戴|交接|卸貨|點收)'),
))
SITE_REVISION = re.compile(r'^(?:更正(?:為|改為)?|現在改為|改為|改成)')
SITE_DIRECTION_REFERENCE = re.compile(r'^(?:前面|後面|旁邊)的')
SITE_PURPOSES = {'開門': 'open', '交接': 'handoff', '卸貨': 'handoff', '點收': 'handoff',
                 '刷卡進入': 'badge_entry', '刷卡入內': 'badge_entry', '刷卡進場': 'badge_entry',
                 '量尺': 'assessment', '估價': 'assessment', '丈量': 'assessment',
                 '套量': 'assessment', '試戴': 'assessment'}

PRIVATE_FIELD_DOCUMENT = r'(?P<document>贊助人(?:的)?地址|原始簽到(?:的)?時間)'
PRIVATE_FIELD_VISIBILITY = re.compile(
    rf'{PRIVATE_FIELD_DOCUMENT}(?:改成|改為)?(?:只有|只(?:能|可)?讓|僅(?:能|可)?讓|只供|僅供|只給|僅給|僅|只)'
    r'(?P<recipient>[^,，。；;]{1,34}?)(?:才|能|可(?:以)?|有權)?(?:查看|查閱|閱讀|看)'
)
PRIVATE_FIELD_FILE_AUDIENCE = re.compile(
    rf'{PRIVATE_FIELD_DOCUMENT}(?:的)?檔案權限(?:只|僅)開給(?P<recipient>[\w]{{1,30}}?)'
)
PRIVATE_FIELD_EDIT = re.compile(
    rf'{PRIVATE_FIELD_DOCUMENT}(?:也|會|可|將)?開給(?P<recipient>[\w]{{1,30}}?)(?:編輯|修改|更動)'
)
PRIVATE_FIELD_SEND = re.compile(
    r'(?:(?:之後|也|我們|我方|我|先|再|會|將|已經|已))*'
    r'(?:寄給|傳給|轉寄給?|發給|提供給|交給|分享給)(?P<recipient>[\w]{1,30}?)'
)
REGISTRATION_CONTACT_FIELD = r'(?:報名(?:表|名冊)(?:上)?(?:記載)?的|報名)(?:手機|手機號碼|聯絡電話)'
REGISTRATION_TEAM_ACCESS = re.compile(
    rf'{REGISTRATION_CONTACT_FIELD}(?:只|僅)(?:供|讓|由|限)(?:我們的|我方的?|本方)?(?:報到組|報到小組)(?:查閱|查看|看)'
)
REGISTRATION_CONTACTS = r'(?:含(?:有)?(?:手機|聯絡電話)的報名(?:表|名冊|名單)|(?:報名(?:名冊|名單|表單)|報名者聯絡資料))'
REGISTRATION_VENUE_DENIAL = re.compile(
    r'(?:場館|場館方)(?:不用|不需要|不得|不能|不會|不)(?:拿到|拿|收取|收到|接收|取得)(?:報名)?(?:名單|名冊|報名表)'
)
REGISTRATION_VENUE_COUNTS = re.compile(
    r'(?:場館|場館方)(?:只|僅)(?:會|能|可)?(?:拿到|收到|取得|收|拿)(?:報名|參加|出席|總|合計)?人數'
)
REGISTRATION_TEAM_ASSIGNMENT = re.compile(
    r'報到(?:工作)?(?:只)?由(?:我們自己|我們|我方|本方)(?:的)?(?:報到)?(?:小組|組)(?:處理|負責|辦理)'
)
REGISTRATION_HOLD = re.compile(
    r'含(?:有)?(?:手機|手機號碼|聯絡電話)的報名(?:名冊|名單|表單)(?:只|僅|會|將|仍)*'
    r'(?:留在|保留在|留存於)(?P<holder>(?:我們的|我方的?|本方)?報到(?:小)?組(?:內)?|組內)'
)
REGISTRATION_SEND = tuple(re.compile(pattern) for pattern in (
    rf'(?:我(?:們|方)?(?:也|會|將|已|先|再)*把)?{REGISTRATION_CONTACTS}'
    r'(?:也|會|將|先|已)*(?:寄給|傳給|轉給|分享給|交給|提供給)(?P<recipient>[\w]{1,24}?)',
    rf'(?P<recipient>[\w]{{1,24}}?)(?:也|會|將|能|可)*(?:收到|取得|接收|拿到|拿){REGISTRATION_CONTACTS}',
))
PUBLICATION_TERM_PREFIX = re.compile(
    r'^(?:(?:委託|服務|合約)(?:條款|條文|約定)?(?:要留|請保留|應保留|應寫|請寫|保留|請列|列明))?'
)
PUBLICATION_SUMMARY = r'(?:成果|對外|結案|匿名統計|統計)摘要'
PUBLICATION_ROWS = r'(?:逐筆(?:原始)?(?:資料|記錄|紀錄)|原始逐筆資料|個人逐筆明細)'
PUBLICATION_SPLIT_PARTS = tuple(re.compile(pattern) for pattern in (
    rf'(?P<item>{PUBLICATION_SUMMARY}|{PUBLICATION_ROWS})(?P<mode>一律不得|不得|不可|不會|不能|一律不|不|也可(?:以)?|可(?:以)?|得)'
    r'(?:對外)?公開(?:的(?:約定|條款|文字))?',
    rf'(?:我們|我方|我)?(?P<mode>一律不得|不得|不可|不會|不能|不|會|將|可以?|得)(?:對外)?公開'
    rf'(?P<item>{PUBLICATION_SUMMARY}|{PUBLICATION_ROWS})',
))

CUSTODY_CREDENTIAL = r'(?P<document>電子鎖(?:的)?(?:臨時|一次性)密碼|訪客車證|訪客停車證|臨時門禁卡|臨時門禁碼)'
CUSTODY_PERSON = r'[\w]{1,20}?'
CUSTODY_ISSUER = r'(?P<issuer>房東|屋主|管理員|物業管理員|保全|門衛|館員|值班人員|我(?:們|方)?|這邊)'
CUSTODY_RECIPIENT = rf'(?P<recipient>{CUSTODY_PERSON})'
CUSTODY_METHOD = r'(?P<method>當面|本人當面|親自|現場|到場|直接)?'
CUSTODY_SEND = r'(?P<verb>寄給|郵寄給|代傳給?|轉傳給?|轉寄給?|傳給|發給|交給|提供給|交付給|送給|給)'
CUSTODY_LEAD = r'(?:(?P<scope>公寓|社區|場館|主辦方)(?:的)?)?'
CUSTODY_TRANSFER_FORMS = tuple(re.compile(pattern) for pattern in (
    rf'(?P<only>只有|只准|僅限){CUSTODY_ISSUER}(?:才)?(?:能|可(?:以)?)(?:把|將){CUSTODY_CREDENTIAL}'
    rf'{CUSTODY_METHOD}{CUSTODY_SEND}{CUSTODY_RECIPIENT}',
    rf'{CUSTODY_LEAD}{CUSTODY_CREDENTIAL}(?P<only>只由|僅由|只准由|限由)?(?:只能|才|會)?(?:由)?'
    rf'{CUSTODY_ISSUER}{CUSTODY_METHOD}{CUSTODY_SEND}{CUSTODY_RECIPIENT}',
    rf'{CUSTODY_LEAD}{CUSTODY_CREDENTIAL}(?:請|讓|由)?{CUSTODY_RECIPIENT}'
    rf'(?P<method>到現場|到場|當面|現場)?(?:向|跟|找){CUSTODY_ISSUER}(?P<verb>領取|索取|領|拿)',
    rf'{CUSTODY_ISSUER}(?:這邊|會|將|會先|等等|待會|先|馬上|直接|可|可以){{0,4}}(?:把|將)'
    rf'{CUSTODY_CREDENTIAL}{CUSTODY_METHOD}{CUSTODY_SEND}{CUSTODY_RECIPIENT}',
    rf'(?:請|麻煩)?(?:把|將){CUSTODY_CREDENTIAL}{CUSTODY_METHOD}{CUSTODY_SEND}{CUSTODY_RECIPIENT}',
))
CUSTODY_WITHHOLD = re.compile(
    r'^(?:我(?:們|方)?(?:這邊)?|這邊|本方)?(?:先|也|都)?(?:不會|不能|不得|不可|不|並未)'
    r'(?:幫忙|再|替您)?(?P<method>代傳|代寄|轉寄|轉傳|郵寄|寄)(?:送|出)?$'
)
CUSTODY_ROLE_ALIAS = {'我': '本方', '我方': '本方', '我們': '本方', '這邊': '本方',
                      '貨運司機': '司機', '送貨司機': '司機'}
CUSTODY_UNKNOWN_ROLE = {'你', '您', '你們', '您們', '他們', '對方'}
CUSTODY_TRANSFER_SIGNAL = re.compile(r'代傳|轉傳|郵寄|交給|寄給|傳給|向.{1,12}領取')
DRAWING_OBJECT = r'(?P<document>配置圖|現場配置圖|場地配置圖|設備配置圖|設備配置平面圖)'
DRAWING_RISK_CONTEXT = re.compile(rf'(?:這份|這張|本次的)?{DRAWING_OBJECT}(?:有|含|包含|標出|標示|標有)'
                                  r'[^,，。；;]{2,34}?(?:的)?(?:位置|出入口|座標|動線)')
DRAWING_AUDIENCE_LIMIT = re.compile(
    rf'(?:這份|本次的|該)?(?:{DRAWING_OBJECT})?(?P<only>只(?:能|准|可)?|僅(?:限|能|可)?)'
    rf'(?:轉給|提供給|交給|寄給|發給|給|讓)(?P<actors>{CUSTODY_PERSON})(?:查閱|查看|參考|看)?'
)
DRAWING_READER_DELIVERY = re.compile(
    rf'(?:請問|想問|是否|麻煩|請|也|再|可以|可|會|已|將)*'
    rf'(?:轉給|提供給|交給|寄給|發給|分享給|給|讓)(?P<actors>[^,，。；;！？]{{1,36}}?)'
    r'(?:一起|一同)?(?:查閱|查看|參考|看|轉寄)?(?:嗎)?'
)
DRAWING_ATTACHMENT = re.compile(rf'(?P<prefix>附上|附了|已附|隨信附上)?{DRAWING_OBJECT}(?(prefix)|(?:已附上|隨信附上))')
DRAWING_AUDIENCE_SEPARATOR = re.compile(r'以及|或|、|和|與|及')
DRAWING_GENERIC_TECH = {'技師', '師傅', '工程師'}
DRAWING_SITE_TECH = re.compile(r'(?:這次|本次|本案)(?:會|來|實際到場)?場勘(?:的)?技師|到場場勘的技師')

DISCLOSURE_DOCUMENT = r'(?P<document>[^、，,。；;！？]{2,55}?)'
DISCLOSURE_RECIPIENT = r'(?P<recipient>[\w ]{2,30}?)'
DISCLOSURE_BAN = r'(?:不得|不可|不可以|不能|不准|禁止|請勿)'
DISCLOSURE_VIEW = r'(?:開放(?:閱覽|查閱|查看)?|開閱|查閱|查看|調閱|檢視|閱覽|閱讀|讀取|看到|瀏覽|登入|讀|看)'
DISCLOSURE_TRANSFER = r'(?:附給|轉給|交給|給|發給|送給|寄給|轉交給?|交付給?|提供給|傳送給?|轉寄給?|傳給)'
DISCLOSURE_SHARE = r'(?:共享給|分享給|開放給|開給)'
DISCLOSURE_CHANGE = r'(?:寫入|寫回|修改|更動)'
DISCLOSURE_OP = rf'(?P<action>{DISCLOSURE_VIEW}|{DISCLOSURE_TRANSFER}|{DISCLOSURE_SHARE}|{DISCLOSURE_CHANGE})'
SIZE_COUNT_SUMMARY = re.compile(r'(?:各)?尺碼(?:的)?(?:總數|件數合計|(?:加總|彙總)(?:件數|數量))')
PRIVATE_FITTING_RECORD = re.compile(r'(?:個人|個別(?:隊員|成員)?的?)(?:試衣表|試穿選碼表)')
INSPECTION_DEVICE = r'(?P<document>[^,，。；;]{0,28}?(?:配電箱|開關箱|配電櫃|電控箱|排程面板|量表))'
INSPECT_DEVICE = r'(?P<action>查|檢查|核對)'
LIMITED_DEVICE_INSPECTION = re.compile(
    rf'{DISCLOSURE_RECIPIENT}(?P<only>只|僅)(?:能|可|准)?{INSPECT_DEVICE}{INSPECTION_DEVICE}'
)
INTERNAL_DEVICE_CONTROL = re.compile(
    rf'{INSPECTION_DEVICE}由(?:我方(?:人員)?|我們(?:的)?(?:人員|人)|本單位(?:人員)?)(?:管理|操作|保管)'
)
DEVICE_CLOSURE_CONTINUATION = re.compile(
    rf'(?:這次|本次|目前)?(?:仍|一律)?(?:不(?:會)?(?:開給|開放給)|不對){DISCLOSURE_RECIPIENT}(?:開放)?'
)
MOCK_DATA_USE = re.compile(
    rf'(?:{DISCLOSURE_RECIPIENT})?(?:試做|試作|試頁|示範)(?:(?P<only>只能|只可|僅能|僅可)|可以?|允許)'
    r'(?P<action>使用|用)(?P<document>(?:虛構|合成|模擬)(?:名單|資料|紀錄|記錄|範例))'
)
CLOSED_DISCLOSURE = re.compile(rf'{DISCLOSURE_DOCUMENT}(?:一律|仍|也)?不(?P<action>開放)$')
DISCLOSURE_ARTIFACT = re.compile(r'資料夾|素材櫃|硬碟|套圖|盤點冊|值班表|排班表|簡報|共編頁|檔案櫃|素材庫|素材|網頁|樣稿|'
                                r'工作站|名冊|評分簿|示意圖|合照|局部照|(?:預覽|試聽|校對)(?:空間|區)|'
                                r'訪查單|點名表|聯絡表|回購表|電話欄|回報|表單|記錄|明細|逐字原稿|份數|人數|件數|桌數|桌號|數量|總數|排序號|'
                                r'(?:匿名|刪除|遮住|剪掉|去除|遮臉).{0,22}(?:合計|版本|節錄稿|小圖)')
DISCLOSURE_SHARE_OBJECT = rf'(?P<action>分享){DISCLOSURE_DOCUMENT}給{DISCLOSURE_RECIPIENT}'
DISCLOSURE_RECEIVE = r'(?:取得|收到|接收|拿到|收下|領取|下載|拿|收)'
HANDOFF_CREDENTIAL_DENIAL = re.compile(
    rf'(?:但|且|也)?(?:不(?:會)?|{DISCLOSURE_BAN})(?P<action>{DISCLOSURE_RECEIVE}|{DISCLOSURE_TRANSFER}|提供){DISCLOSURE_DOCUMENT}'
)
CREDENTIAL_WITHHOLDING = re.compile(
    rf'(?:我們|我方)?(?:先|仍|一律)?不(?:會)?(?P<action>提供|給|轉寄|交付|傳送|借出|交出){DISCLOSURE_DOCUMENT}'
)
DELIVERY_ROLES = frozenset({'司機', '送貨司機', '貨運司機', '送貨員', '送貨人員', '配送員', '配送人員', '搬運人員'})
DISCLOSURE_PAIR_DENIALS = tuple(re.compile(pattern) for pattern in (
    rf'(?:{DISCLOSURE_RECIPIENT})?(?:不開放|不讓|{DISCLOSURE_BAN})'
    rf'(?P<action>{DISCLOSURE_RECEIVE}|{DISCLOSURE_VIEW}|提供){DISCLOSURE_DOCUMENT}',
    rf'{DISCLOSURE_DOCUMENT}(?:不|{DISCLOSURE_BAN})(?P<action>送交|傳送給|{DISCLOSURE_TRANSFER}){DISCLOSURE_RECIPIENT}',
))
DISCLOSURE_RESTRICTIONS = tuple(re.compile(pattern) for pattern in (
    rf'{DISCLOSURE_RECIPIENT}{DISCLOSURE_BAN}{DISCLOSURE_OP}{DISCLOSURE_DOCUMENT}',
    rf'{DISCLOSURE_DOCUMENT}(?:一律|都|仍|先)?(?:{DISCLOSURE_BAN}|不|沒)(?P<action>{DISCLOSURE_TRANSFER}|{DISCLOSURE_SHARE}){DISCLOSURE_RECIPIENT}',
    rf'{DISCLOSURE_DOCUMENT}(?:{DISCLOSURE_BAN}|不)(?:對|讓){DISCLOSURE_RECIPIENT}(?:再)?{DISCLOSURE_OP}',
    rf'{DISCLOSURE_DOCUMENT}(?:{DISCLOSURE_BAN}|不)開放(?:給)?{DISCLOSURE_RECIPIENT}(?P<action>{DISCLOSURE_VIEW})',
))
DISCLOSURE_READ_SCOPES = tuple(re.compile(pattern) for pattern in (
    rf'{DISCLOSURE_DOCUMENT}(?:只(?:能)?讓|僅(?:能)?讓|只供|僅供|只有){DISCLOSURE_RECIPIENT}'
    rf'(?:可以|能|可|才可|才能)?(?P<action>{DISCLOSURE_VIEW})',
    rf'(?P<action>能讀到|可讀到|能看到|可看到){DISCLOSURE_DOCUMENT}的人(?:只限|僅限){DISCLOSURE_RECIPIENT}',
))
DISCLOSURE_ROLES = re.compile(r'、|以及|(?<=[人員組者師])(?:和|與|及)')
DISCLOSURE_PLAN = r'(?:(?:我(?:們|方)?|這邊)?(?:也)?(?:會|將|已經|已|可以|可|允許|同意)(?:把|將)?)'
DISCLOSURE_GRANTS = tuple(re.compile(pattern) for pattern in (
    rf'{DISCLOSURE_RECIPIENT}(?:可以|可|允許|能|將|會){DISCLOSURE_OP}{DISCLOSURE_DOCUMENT}',
    rf'{DISCLOSURE_RECIPIENT}(?:可以|可|直接|將|會|已)(?P<action>{DISCLOSURE_RECEIVE}){DISCLOSURE_DOCUMENT}',
    rf'{DISCLOSURE_DOCUMENT}(?:也)?(?:可以|可|將|會|已經|已)(?:一併|一起)?'
    rf'(?P<action>{DISCLOSURE_TRANSFER}|{DISCLOSURE_SHARE}){DISCLOSURE_RECIPIENT}',
    rf'{DISCLOSURE_PLAN}{DISCLOSURE_SHARE_OBJECT}',
    rf'{DISCLOSURE_PLAN}{DISCLOSURE_DOCUMENT}(?P<action>{DISCLOSURE_TRANSFER}|{DISCLOSURE_SHARE}){DISCLOSURE_RECIPIENT}',
    rf'{DISCLOSURE_DOCUMENT}(?:可以|可|會|已)(?:對|讓){DISCLOSURE_RECIPIENT}{DISCLOSURE_OP}',
    rf'(?:我(?:們|方)?|這邊)?已(?:經)?(?P<action>{DISCLOSURE_SHARE}){DISCLOSURE_RECIPIENT}的{DISCLOSURE_DOCUMENT}連結(?:也)?(?:會|已)?(?:一併|隨信)?附上',
    rf'(?:我(?:們|方)?|這邊)?(?:也|會|將|已|一併|隨信){{0,4}}附上(?:.{{1,55}}?(?:以及|連同|及|、))?'
    rf'已(?:經)?(?P<action>{DISCLOSURE_SHARE}){DISCLOSURE_RECIPIENT}的{DISCLOSURE_DOCUMENT}連結',
    rf'{DISCLOSURE_DOCUMENT}(?:也|將|會|已|已經|一併|隨信){{0,4}}(?P<action>附上|寄出|送出)',
))
DISCLOSURE_ALTERNATIVES = tuple(re.compile(pattern) for pattern in (
    rf'(?:給|供){DISCLOSURE_RECIPIENT}(?P<action>{DISCLOSURE_VIEW})的(?P<only>只要|只需|只限(?:於)?){DISCLOSURE_DOCUMENT}',
    rf'{DISCLOSURE_RECIPIENT}(?P<only>只|僅)(?:能|可|准)?(?P<action>{DISCLOSURE_VIEW}){DISCLOSURE_DOCUMENT}',
    rf'(?:只能|只可|只准|僅能|僅可)(?:把|將){DISCLOSURE_DOCUMENT}(?P<action>{DISCLOSURE_TRANSFER}){DISCLOSURE_RECIPIENT}',
    rf'{DISCLOSURE_RECIPIENT}(?:的)?(?P<action>登入|檢視|讀取|存取)權限(?:只|僅)限(?:於)?{DISCLOSURE_DOCUMENT}',
    rf'(?:.{{1,24}}?(?:入口|系統|平台))?(?:只|僅)讓{DISCLOSURE_RECIPIENT}(?P<action>{DISCLOSURE_VIEW}){DISCLOSURE_DOCUMENT}',
    rf'(?:只|僅)(?:能|可|准)?{DISCLOSURE_SHARE_OBJECT}',
    rf'{DISCLOSURE_RECIPIENT}(?P<only>只|僅)(?:能|可|會|准)?(?P<action>{DISCLOSURE_RECEIVE}){DISCLOSURE_DOCUMENT}',
    rf'(?P<only>只|僅)(?:能|可|會|准)?(?P<action>提供|交付){DISCLOSURE_DOCUMENT}給{DISCLOSURE_RECIPIENT}',
    rf'(?P<only>只|僅)(?:能|可|會|准)?(?P<action>提供){DISCLOSURE_DOCUMENT}',
    rf'(?:.{{1,22}}?(?:交接|報到|對帳|統計))(?P<only>只|僅)(?:能|可|會)?(?P<action>給|提供){DISCLOSURE_DOCUMENT}',
    rf'(?:{DISCLOSURE_RECIPIENT})?(?:可|可以)(?:到|在){SITE_PLACE}(?P<action>{DISCLOSURE_VIEW}){INSPECTION_DEVICE}',
    rf'{INSPECTION_DEVICE}(?:可|可以)(?:在|於){SITE_PLACE}(?P<action>{DISCLOSURE_VIEW})',
)) + (LIMITED_DEVICE_INSPECTION, MOCK_DATA_USE)
DISCLOSURE_REDRAFT = re.compile(r'^(?:更正(?:為|改為)?|現在改為|改為|改成)')
DISCLOSURE_VARIANT = re.compile(r'(?:的)?(?:刪節稿|刪節版|遮蔽版|去識別版|節錄|摘錄|節本)$')
DISCLOSURE_COPY = re.compile(r'(?:的)?(?:完整副本|副本|複本|影本)$')
DISCLOSURE_RECIPIENT_ALIAS = {'店裡': '店家', '貴店': '店家', '店方': '店家', '承印端': '承印方'}
DISCLOSURE_RELATIVE_RECIPIENTS = {'他們', '對方'}
PANEL_LOGIN = re.compile(
    rf'^(?P<actor>[^,，。；;]{{1,22}}?)(?:是否)?(?P<denial>{DISCLOSURE_BAN})?(?:可以|可|能|允許|會|將|已)?'
    r'(?:先|直接)?登入(?:到|至)?(?P<panel>[^,，。；;]{1,24}?(?:面板|控制台|管理後台|管理介面))'
    r'(?:(?:查閱|查|查看|看|核對|檢查|管理|調整).{1,30})?嗎?$'
)
SCHEDULE_CONTROL = re.compile(
    r'^(?P<past>過去|以往|之前|先前)?(?:只有|僅有)(?P<actor>[^,，。；;]{2,20}?)(?:才能|才可|可|可以|能)'
    r'(?:調整|修改|更改|管理)(?P<schedule>[^,，。；;]{1,24}排程)$'
)
SCHEDULE_ACCESS_GRANT = re.compile(
    r'^(?P<actor>[^,，。；;]{1,20}?)(?:也)?(?:可以|可|能|會|將|已)(?:直接|先)?'
    r'(?:調整|修改|更改|管理)(?P<schedule>[^,，。；;]{1,24}排程)嗎?$'
)
REAFFIRMED_SCOPE = re.compile(r'^(?:這次|本次|目前)(?:也(?:是|一樣)|仍(?:是|沿用)|同樣|照舊)$')
PANEL_SALUTATION = re.compile(r'^(?P<actor>[^,，。；;]{2,25}?)(?:您|你)好$')
PANEL_VENDOR = re.compile(r'維修|維護|技師|外包|廠商|承包|客服')
CONSENTED_TRANSCRIPT_ACCESS = re.compile(
    r'^(?:這輪|本輪|這次|本次)?(?:只|僅)(?:能|可)?讓(?P<recipient>[^,，。；;]{1,18}?)'
    r'(?:看到|查閱|讀取|閱讀|看)(?P<consenter>[^,，。；;]{2,18}?)(?:已)?(?:同意|授權)公開的'
    r'(?P<document>[^,，。；;]{0,24}逐字稿)$'
)
OTHER_MEDIA = re.compile(r'(?:其餘|剩餘|其他|未公開|未同意公開的?)(?:的)?(?:片段|音訊|影片|影音|錄音|錄影)(?:檔案|檔)?')
MEDIA_RETENTION = re.compile(
    rf'^{OTHER_MEDIA.pattern}(?:仍|先)?(?:留在|保留在|放在|在)(?P<holder>[^,，。；;]{{1,24}}?(?:帳號|工作區|資料夾))(?:內|裡|中)$'
)
MEDIA_RELEASE = re.compile(r'對外分享|分享給|開放給|提供給|轉寄給|交給|讓.{1,14}(?:觀看|看到|查閱)|一併開通|開放|公開給')
UNPROVEN_TRANSCRIPT = re.compile(r'(?:可公開|同意公開|授權公開)的[^,，。；;]{0,24}逐字稿')
LOCKER_NUMBER_ACCESS = re.compile(
    r'^(?P<actor>[^,，。；;]{2,20}?)(?:只|僅)?(?:可以|可|能)(?:查閱|查看|看|讀取)'
    r'(?P<extent>我承租的|我租用的|我的|自己承租的|自己的|所有|全部|各租客的|各人的)?'
    r'(?:櫃號|櫃位編號|置物櫃號碼)$'
)
LOCKER_ALL = frozenset({'所有', '全部', '各租客的', '各人的'})
PICKUP_RECORD = r'(?:領物|領取|取件)(?:紀錄|記錄|明細)'
PICKUP_OWNER_ONLY = tuple(map(re.compile, (
    rf'^(?P<owner>[^,，。；;]{{2,18}}?)的{PICKUP_RECORD}(?:只|僅)(?:可|能|限)本人(?:可|能)?(?:查閱|查看|看|讀取)$',
    rf'^{PICKUP_RECORD}(?:只|僅)(?:有|供|限|讓)(?P<owner>[^,，。；;]{{2,18}}?)本人(?:可|能|才可|才能)?(?:查閱|查看|看|讀取)$',
)))
PUBLIC_PICKUP_FIELD = re.compile(r'(?:領物|領取|取件)(?:紀錄|記錄|明細|日期|時間|時間戳|者)')
MANAGER_VIEW = re.compile(r'管理(?:端|介面|後台)|管理員|櫃檯')
VISIBLE_FIELD = re.compile(r'可以?看|查看|查閱|看得到|讀取|列在|顯示|開放|提供|交給|(?:只|僅)(?:限|供|讓)')
FIELD_WITHHOLDING = re.compile(r'不(?:會|可|得|能)?(?:讓|在|列|顯示|開放|提供|對外)|不(?:可|得|能)?分享|不得|不要|不准|請勿')
PREVIEW_ITEM = r'(?:樣品|樣本|範本|試件)'
SITE_PREVIEW_ONLY = re.compile(rf'^(?:只|僅)(?:可|能)?(?:到|在|於){SITE_PLACE}(?:看|觀看|查看|試看|預覽){PREVIEW_ITEM}$')
SITE_BRING_PREVIEW = re.compile(rf'^{PREVIEW_ITEM}(?:請|可以|可|須)?(?:先)?(?:帶到|拿到|送到|送至){SITE_PLACE}嗎?$')

LICENSE_PURPOSES = tuple((purpose, re.compile(pattern)) for purpose, pattern in (
    ('internal_bid', r'(?:內部|封閉|非公開).{0,12}比稿|比稿.{0,12}(?:內部|封閉|非公開)'),
    ('published_video', r'上架影片|公開影片|影片.{0,8}(?:公開|上架)|公開上架'),
    ('print_leaflet', r'紙本(?P<edition>[^，,。；;！？]{0,16}?(?:摺頁|折頁|手冊|導覽冊))'),
    ('social', r'社群(?:媒體|平台|宣傳圖|宣傳|圖)'),
    ('newsletter', r'電子報(?:刊登|刊載|刊出)|(?:刊登|刊載|刊出).{0,8}電子報'),
    ('website', r'官網|官方網站'),
    ('paid_course', r'(?:付費|收費)(?:線上)?(?:課程|課)'),
    ('teaching', r'教材|教案'),
    ('subtitles', r'字幕(?:修訂|校對)|(?:修訂|校對)字幕'),
    ('current_revision', r'(?:這一版|這版|本版|本次定稿|當前版本)(?:稿件)?'),
    ('future_revision', r'(?:後續版|下(?:一)?版|日後版本|所有版本)(?:稿件)?'),
    ('live_demo', r'現場(?:示範|演示)|(?:到場|實地)示範'),
    ('resale', r'(?:另外|另行|單獨)?(?:發售|轉售|販售|銷售|銷賣)'),
))
LICENSE_ASSET = (r'[\w《》-]{0,24}?(?:《[^《》\n]{2,38}》|演示錄影|示範錄影|演示影片|示範影片|試讀音檔|'
                 r'字稿|對照詞表|提案原稿|線稿|插圖|摘要|作品|這批試讀)')
LICENSE_SCOPE = re.compile(
    rf'^(?:可能|這次|本次|目前|我們的|我方的)?(?:(?P<asset>{LICENSE_ASSET})(?:的)?)?'
    r'(?P<authority>作品使用範圍|使用(?:範圍|權限|權利)|權利|使用權|授權(?:範圍)?|合作(?:範圍)?)'
    r'(?P<operator>只(?:包括|涵蓋|含|限於?|供|能|准|可)|僅(?:限於?|含|供|涵蓋|可)|限定(?:於)?|限於?|涵蓋|也涵蓋|是|包括)'
    r'(?P<purpose>.{2,55})$'
)
LICENSE_ASSET_SCOPE = re.compile(
    rf'^(?:(?:本次|這次)?[\w]{{0,16}}(?:校對員|審校員|譯者|編輯)限用(?P<role_asset>{LICENSE_ASSET})(?:做|進行)'
    rf'|(?P<asset>{LICENSE_ASSET})(?:只供|僅供|限(?:於)?))(?P<purpose>.{{2,48}})$'
)
LICENSE_BEHAVIOR = re.compile(r'留(?:做|作)|用於|用作|拿來做|收進|剪(?:進|入|成)|轉貼|製作|上架|發售|轉售|刊登|刊載|授權|另(?:議|談)|使用')
LICENSE_EXPLICIT_GRANT = re.compile(r'可以|允許|同意|歡迎|(?:會|將)(?=.{0,14}(?:剪|做|製作|用|轉貼|收進|發售))')
LICENSE_DEFER = re.compile(r'另(?:行)?(?:商議|討論|協商|授權|議|談)|另(?:做|錄|約錄)')
LICENSE_OCCURRENCES = re.compile(r'(?P<count>[\d一二兩三四五六七八九十]+)次')
LICENSE_OTHER_ASSET = re.compile(r'另一(?:份|批|件|版)|其他(?:影片|錄影|文件|作品)|(?:上一|舊|前一)版')
LITERAL_LICENSE_ASSET = (r'(?:展示圖|設計圖|海報|場刊|地圖|(?:課程)?講義|攝影成品|影像|'
                         r'(?:活動|整理前後的|清理前後的)?照片|插畫|圖稿|會徽|標誌|錄影|(?:完成的)?短片)')
LITERAL_LICENSE_ASSET_REF = rf'(?:現場)?{LITERAL_LICENSE_ASSET}'
LITERAL_LICENSE_PARTY = r'[\w]{0,14}?(?:公司|工作室|業者|承包商|工房|館方|承辦方)'
LITERAL_PARTY_LICENSE_DENIAL = re.compile(
    rf'^(?P<party>{LITERAL_LICENSE_PARTY})(?:(?:不得|不可|不能)(?:(?:將|把)(?P<asset>{LITERAL_LICENSE_ASSET_REF}))?'
    r'(?P<purpose>.{2,54})|沒有(?P<no_right>.{2,48})的權利)$'
)
LITERAL_LICENSE_SCOPE = re.compile(
    rf'^(?P<asset>{LITERAL_LICENSE_ASSET_REF})(?:的?(?:授權|使用權)(?:範圍)?)?(?:這次|本次|也|另|還)?'
    r'(?P<mode>只(?:能|可)?|僅(?:能|可)?|限於?|可以|可)(?:授權|允許|限於?|准許|獲准)?(?P<purpose>.{2,54})$'
)
LITERAL_LICENSE_DENIAL = re.compile(
    rf'^(?:(?P<asset>{LITERAL_LICENSE_ASSET_REF})(?:的)?)?'
    r'(?:(?P<denial>授權(?:範圍)?(?:不包含|不包括|不涵蓋|不含)|不授權|不得)(?P<before>.{2,62})'
    r'|(?P<after>.{2,62}?)不在(?:這次|本次|本案)?授權(?:範圍)?(?:內|裡))$'
)
LITERAL_LICENSE_DEFERRAL = re.compile(
    r'^(?P<purpose>.{2,60}?)(?:均|都|仍)?(?:需要|需|須|要|得)'
    r'另(?:外|行)?(?:(?:取得|申請|簽訂|談|議定|確認)授權|談|議)$'
)
PLACEMENT_PURPOSES = tuple((key, re.compile(pattern)) for key, pattern in (
    ('weekly_calendar', r'(?:本週|當週|該週).{0,6}(?:活動日曆|活動行事曆).{0,8}(?:列|刊|登)'),
    ('recruitment', r'招生(?:宣傳|文宣|廣告)'),
    ('in_store_display', r'(?:店內|門市內|店裡).{0,24}(?:展示|陳列)'),
    ('paid_ads', r'付費廣告'),
    ('social_ads', r'社群(?:平台)?(?:廣告|推廣)'),
    ('in_store_menu', r'(?:店內|內用|店裡(?:的)?)菜單'),
    ('delivery_platform', r'外送平台'),
    ('current_batch_embroidery', r'(?:繡|刺繡).{0,9}(?:在|到)?(?:本批|這一批|這批|此批)方巾'),
    ('next_batch_sale', r'(?:下一批|另開一批).{0,16}(?:對外)?(?:販售|出售|銷售)'),
    ('retail', r'零售|(?:實體|門市|店內).{0,18}(?:購買|結帳)'),
    ('online_listing', r'(?:網店|網路商店).{0,10}(?:上架|銷售|販售)|上架.{0,12}(?:網店|網路商店)'),
    ('transaction_agents', r'提供給.{0,14}雙方代理人'),
    ('sales_display', r'(?:自家|自用)(?:的)?銷售展示'),
    ('full_live_audio', r'公開.{0,4}完整演出錄音'),
))
PLACEMENT_STOREFRONT_SAMPLE = re.compile(r'(?:放|在|於)(?:[^，,。；;]{0,12}?書店)?(?P<location>[\w]{2,14}?)'
                                         r'(?:門市|分店|店)(?:供|讓|給)?(?:來客|顧客|訪客)?(?:試香|試聞)')
PLACEMENT_HIGHLIGHT = re.compile(r'(?:本場|這場|當場)\s*(?P<seconds>[一二兩三四五六七八九十百\d]+)\s*秒(?:的)?花絮')
PLACEMENT_ASSETS = tuple((name, re.compile(pattern)) for name, pattern in (
    ('演出紀錄', r'花絮|完整演出錄音'),
    ('試香組', r'試香|試聞'), ('報告', r'(?:驗屋|檢查|檢測)?報告'),
))
PLACEMENT_LOGO = re.compile(r'(?:協會|據點|基金會|社團|品牌|公司)標誌')
PLACEMENT_NAME = r'(?:活動名稱|聯名名稱)'
PLACEMENT_NAME_OBJECT = re.compile(rf'(?:列(?:出)?|拿(?:去)?|把|將|用(?!途|於)|放)(?P<label>[\w]{{0,14}}?)(?P<kind>{PLACEMENT_NAME})')
PLACEMENT_NAME_SUBJECT = re.compile(rf'^(?P<label>[\w]{{0,14}}?)(?P<kind>{PLACEMENT_NAME})')
PLACEMENT_NAMED_STORE = re.compile(r'(?:在|於)(?P<site>[\w]{2,12}?)(?:店內|門市內)')
PLACEMENT_TRANSACTION = re.compile(r'(?P<transaction>本次|這次|下次|下一筆|其他|上次)(?:交易|買賣)')
PLACEMENT_OTHER_PERFORMANCE = re.compile(r'(?:上週|上一場|上次|前一場|其他場)(?:的)?.{0,6}(?:花絮|完整演出錄音)')
PLACEMENT_MIXED_DURATION = re.compile(r'(?P<digits>\d+)(?P<unit>十|百)')
PLACEMENT_END = re.compile(r'(?:至|到|截至|只到)(?P<end>(?:本|當|下)(?:週[一二三四五六日天]|月底)|\d+[/-]\d+)')
PLACEMENT_ROLE = re.compile(r'^(?:更正為|改為|改成)?(?:現在|本次|這次|本案)?(?:我(?:們|方)?)?'
                            r'(?:(?:只|僅)?(?:授權|同意|允許)(?:給|由)?)?'
                            rf'(?P<party>{LITERAL_LICENSE_PARTY}|花店|書店|工坊|合作方|烘豆師|市集主辦(?:方|單位)?)'
                            r'(?=(?:也|還|仍|亦)?(?:可|能|只|僅|把|將|獲准))')
PLACEMENT_HYPOTHETICAL = re.compile(r'^(?:[^，,。；;]{0,12})?(?:假設|假如|舉例)(?:[：:]|的[例情])')
PLACEMENT_MUST_ALLOW = re.compile(r'(?:不能|不得|不可)不(?:讓|允許|同意)')
PLACEMENT_PHOTO = re.compile(r'照片|相片')
PLACEMENT_PHOTO_OBJECT = re.compile(r'(?:使用|拿(?:去)?|把|將|用(?!途|於|作))(?P<label>[^，,。；;！？《》]{0,18}?)(?:照片|相片)')
PLACEMENT_PHOTO_SUBJECT = re.compile(r'^(?P<label>[^，,。；;！？《》]{0,18}?)(?:照片|相片)')
PLACEMENT_DISPLAY_SUBJECT = re.compile(r'(?:展示|陳列)(?P<label>[^，,。；;！？]{2,12}?)成品')
PLACEMENT_OTHER_ASSET = re.compile(r'另一(?:家|個|張|組).{0,9}(?:標誌|照片|名稱|報告)|其他(?:照片|標誌|名稱|報告)')
PLACEMENT_EXCLUSION = re.compile(r'不得|不可|不能|不含(?:有)?|不包含|不包括|不授權|沒有.{0,28}(?:使用權|權利)')
PLACEMENT_ONLY = re.compile(r'只(?:能|能夠|可|獲准|限|放|供)|僅(?:能|可|限|放|供)')
PLACEMENT_GRANT = re.compile(r'(?:^授權|(?:也|亦|還)?可(?:以|把|將|提供|放|在|於|由|用|列|做|製作|刊|直接|公開|繡|供)|'
                             r'^可(?:在|讓)|^(?:(?:這|本)批)?(?:也|還|另)(?:可|請)|(?:同意|允許)(?:把|將|在|以|做|使用)|'
                             r'(?:將|會)(?:先|再|另外|直接)?(?:把|將|公開|用|投放|放|列|登|繡|提供|出現在|顯示在|刊載於))')
PLACEMENT_DEFERRAL = re.compile(r'(?:須|請|需|得)(?:再)?另(?:外|行)?(?:取得.{0,8}(?:授權|同意)|授權|談|議|確認授權)$')
PLACEMENT_RESTRICTED_PARTY = re.compile(rf'^(?P<party>{LITERAL_LICENSE_PARTY})(?={PLACEMENT_EXCLUSION.pattern})')
PLACEMENT_REFERENCE = re.compile(r'^(?:也|還|另|亦|這批|這些|這項)')
PLACEMENT_PAIR_REFERENCE = re.compile(r'(?:這|該|此)(?:項使用權|些照片|批照片|張照片)|(?:用|使用)標誌')
PLACEMENT_PAIR_LINK = re.compile(r'\s*[,，;；。\n]\s*(?:然而|但是|但|不過)?\s*')
PLACEMENT_ROLE_LINK = re.compile(r'\s*(?:也|還|仍|亦)\s*')
PLACEMENT_STOREFRONT_EXCLUSIONS = frozenset({'literal:placement:retail', 'literal:placement:online_listing'})
LITERAL_LICENSE_PURPOSE = re.compile(
    r'紙本|內頁|封面|重印|印發|印刷|印製|印給|課程|教學|教材|複習|展示|回顧頁|商品頁|販售|展場|宣傳|'
    r'官方帳號|作品集|公告|招生文宣|付費廣告|(?:接|承作).{0,20}訂單'
)
COURSE_DISTRIBUTION = tuple(map(re.compile, (
    r'^(?P<period>本期|下期)向(?P<audience>.{2,25})(?:印發|印給)$',
    r'^(?:印給|印發給)(?P<period>本期|下期)(?P<audience>.{2,25})$',
)))


DELIVERY_WINDOW_TERM = re.compile(r'^(?P<activity>送餐|送貨|配送|交件|交貨)(?:條件|條款|約定)')
DELIVERY_WINDOW_EDIT = re.compile(r'寫(?:明|成)?|改(?:成|為|回)|保留|要求|限定|只限|約定')
DELIVERY_WINDOW_MEALS = re.compile(r'送餐|餐點配送|餐盒配送')
DELIVERY_WINDOW_GOODS = re.compile(r'送貨|配送|交件|交貨|送達|到貨')
DELIVERY_WINDOW_WEEKDAY = re.compile(r'平日|週間|週一(?:到|至)週五|星期一(?:到|至)星期五')
DELIVERY_WINDOW_WEEKEND = re.compile(r'(?:週末|周末|假日|(?:週|星期)[六日天])')
DELIVERY_WINDOW_ALTERNATE_WEEKEND = re.compile(r'(?:或|也(?:可|能|能安排))\s*(?:週末|周末|假日|(?:週|星期)[六日天])')

DELIVERY_WINDOW_PERIOD = re.compile(r'中午|午間|上午|早上|下午|晚間|晚上')
DELIVERY_WINDOW_PERIOD_ALIAS = {'早上':'上午','午間':'中午','晚上':'晚間'}
DELIVERY_WINDOW_STAFFED = re.compile(r'櫃(?:台|檯|臺)(?:有人|有(?:櫃務)?人員|有值班人員|有值班)')
DELIVERY_WINDOW_EMPTY_DESK = r'櫃(?:台|檯|臺)(?:無人|沒人|沒有人)'
DELIVERY_WINDOW_UNSTAFFED = re.compile(
    rf'{DELIVERY_WINDOW_EMPTY_DESK}(?:時|也(?:可以|可|能)|仍(?:可以|可|能))')
DELIVERY_WINDOW_EMPTY_LINK = re.compile(r'[ \t]*(?:也|亦|仍)?[ \t]*')
DELIVERY_WINDOW_LEAVE = re.compile(r'^(?:可以|可|會|能)(?:先|直接)?(?:放|寄放|代收|交件|交貨)')

DELIVERY_WINDOW_UNSTAFFED_DENIAL = re.compile(
    r'櫃(?:台|檯|臺)(?:無人|沒人)(?:時)?(?:不得|不能|不准|不可|不會)(?:放|交|送|代收)')
DELIVERY_WINDOW_OTHER_BATCH = re.compile(r'^(?:另(?:一)?|別|其他)(?:一)?(?:批|件|次|家)')
DELIVERY_GUARD_OUTSIDE = re.compile(
    r'(?:超過|逾(?:時|期)|晚於|早於|[^，,。；;]{0,10}(?:時段|時間|窗口)(?:之)?(?:外|以外))[^，,。；;]{0,15}警衛')
DELIVERY_GUARD_NO_RECEIPT = re.compile(r'警衛(?:不會|不|無法|不能|不得|不可)(?:代)?收')
DELIVERY_GUARD_MAY_RECEIVE = re.compile(r'警衛(?:也|仍|還)?(?:可以|可|會|能)(?:代)?收')
DELIVERY_CLOCK_ATOM = re.compile(
    r'(?:上午|早上|中午|下午|晚間|晚上)?(?:\d{1,2}:\d{2}|[零〇一二兩三四五六七八九十\d]{1,3}點'
    r'(?:半|[零〇一二兩三四五六七八九十\d]{1,3}分?)?)')
DELIVERY_CLOCK_RANGE = re.compile(
    rf'(?P<start>{DELIVERY_CLOCK_ATOM.pattern})[ \t]*(?:到|至|–|—|~|-)[ \t]*(?P<end>{DELIVERY_CLOCK_ATOM.pattern})(?![\d:])')
RETURN_COMPLETION_TOPIC = re.compile(r'歸還|返還|交還|還件|退回')
RETURN_COMPLETION_DECISION = re.compile(r'以[^，,。；;]{2,26}為準|(?:才算|才視為|才認定|才作為)(?:完成|歸還)')
RETURN_DRIVER_SCAN = re.compile(r'(?:司機|配送員)(?:到場)?(?:掃碼取件|掃碼收件|取件時掃碼|收件時掃碼)')
RETURN_WAREHOUSE_ENTRY = re.compile(r'物流(?:中心)?入庫|物流(?:中心)?(?:登記|掃碼)入庫|倉庫入庫')
RETURN_REJECT_WAREHOUSE = re.compile(
    r'^(?:別|不要|不得|不能|不可以)(?:寫成|改為|改成|以)?(?:物流(?:中心)?入庫|倉庫入庫)(?:才算完成|為準)?$')
RETURN_DIFFERENT_SCOPE = re.compile(r'^(?:另(?:一)?|其他|別)(?:批|台|臺|組|案|筆)|^(?:舊案|前案|上次)')
RETURN_COMPLETION_ATTRIBUTION = re.compile(r'^(?:物流|司機|承運商|倉庫)(?:說|稱|表示|提議|建議|通知)')
RETURN_EVIDENCE_DENIAL = re.compile(r'(?:不以|不把|不等於|不是)(?:物流(?:中心)?入庫|倉庫入庫)')


CONTRACT_PAYMENT_LEAD = re.compile(r'(?:付款|扣款|請款)(?:條件|條款|約定)|(?:尾款|第一期款|首期款)那段')
CONTRACT_PAYMENT_EDIT = re.compile(r'(?:保留|改(?:成|為|回|寫)|換成|列明|寫(?:明|成)|約定|定為)')
CONTRACT_FIRST_PAYMENT = re.compile(r'第(?:一|1)期(?:工程|請)?款|首期(?:請)?款')
CONTRACT_FINAL_PAYMENT = re.compile(r'尾款')
CONTRACT_PAYMENT_CHECKS = tuple((name,re.compile(pattern)) for name,pattern in (
    ('signed_inspection', r'驗收簽單|驗收單(?:已|須|都)?(?:簽妥|簽署|簽完|簽名)|(?:簽妥|簽完|簽署)(?:驗收單|驗收文件)'),
    ('inspection', r'驗收(?:(?:完成|完畢|完|通過)|(?=後|之後|才|再))|驗完'),
    ('clear_site', r'撤場|清場'),
    ('handover', r'點交'),
))
CONTRACT_PAYMENT_AFTER = re.compile(
    r'(?:完(?:成|畢)?|以後|之後|後|通過)?(?:才|再)(?:可以|可|能|得)?(?:請|付|收|扣|支付|安排付款)|'
    r'(?:簽妥|簽完|驗完|驗收完|點交完|以後|過後|完成後|完畢後|之後|後)(?:再)?(?:請|付|收|扣|支付)')
CONTRACT_INSPECTION_LIMIT = re.compile(
    r'(?:交貨|到貨|收貨|收到貨)後\s*(?P<days>\d+|[一二兩三四五六七八九十百]+)'
    r'\s*(?:個)?\s*(?:日曆日|曆日|天|日)(?:以)?內')
CONTRACT_PAYMENT_HOLD = re.compile(
    r'保留\s*(?:(?P<tens>[一二兩三四五六七八九十])成|(?P<pct>\d{1,3})\s*%)')
CONTRACT_PAYMENT_EARLY = re.compile(
    r'(?:前|尚未完成|還沒完成|未完成|未簽|還沒簽)(?:就可以|就可|就|即可|即|可以|可|也能|也可|照常)'
    r'(?:以|先)?(?:請|付|收|扣|支付)|(?:未經|不用|無須|不必)(?:驗收|簽單|點交|撤場)|'
    r'先(?:請|付|收|扣|支付)(?:第一期款|首期款|尾款)[，,]?(?:然後|之後)?(?:才|再)(?:驗收|簽單|點交|撤場)')
CONTRACT_PAYMENT_DISCURSIVE = re.compile(r'另(?:行|再)?(?:討論|確認|決定)|後續再議|時間再談')
CONTRACT_PAYMENT_LIMITED_GATE = re.compile(r'只要|僅需|只需|只須|唯一(?:條件|要求)')
CONTRACT_PAYMENT_AUTHORIZATION = re.compile(r'(?:就可以|就可|就能|即可以|即可|即能)(?:請|付|收|扣|支付)')

WAYBILL_DOCUMENT = re.compile(r'回單|簽收回條|簽收回執')
WAYBILL_COPY_NUMBER = r'[一二兩三四五六七八九十百]+|\d+'
WAYBILL_COPIES = re.compile(
    rf'(?:紙本\s*(?:一式|共|各)?|一式)\s*(?P<count>{WAYBILL_COPY_NUMBER})\s*份')
WAYBILL_REQUEST = re.compile(r'改回|改成|改為|保留|準備|備(?:妥|齊)|須|要|應(?:以|為)|請(?:用|將|給)')
WAYBILL_RECIPIENT = re.compile(r'收件人|收貨人|收貨方')
WAYBILL_SIGNING_PROXY = re.compile(r'代(?:替)?(?:收件人|收貨人|收貨方)簽')
WAYBILL_OTHER_COPY = re.compile(r'^(?:另(?:一)?(?:張|份|批)|其他(?:張|份|批))')
WAYBILL_UNSIGNED = re.compile(r'(?:尚未|還沒)(?:由[^，,。；;]{1,10})?簽')

WAYBILL_OTHER_SIGNER = re.compile(r'(?:改由|僅由|只由|只請|由)(?:寄件人|物流人員|司機|配送員|出貨方)(?:[^，,。；;]{0,8})簽')
WAYBILL_SIGN = re.compile(r'簽(?:收|名|字|署)?|親簽')
WAYBILL_EACH = re.compile(r'每份|各份|份(?:均|都|皆|各)|全數(?:都)?(?:須|要|請)?')
WAYBILL_SIGN_LIMIT = re.compile(
    rf'(?:只|僅)(?:需(?:要)?|要|請|讓)?(?:由)?(?:收(?:件人|貨人|貨方))?'
    rf'簽(?:名|收|字|署)?(?:其中)?\s*(?P<count>{WAYBILL_COPY_NUMBER})\s*份')
WAYBILL_ALL_COUNT = re.compile(rf'(?P<count>{WAYBILL_COPY_NUMBER})\s*份(?:均|都|皆|各)')
WAYBILL_WAIVED = re.compile(r'不(?:用|必|需(?:要)?|須)(?:再)?(?:請|由)?(?:收件人)?(?:簽名|簽收|簽字)|免簽(?:名|收|字)?')
WAYBILL_NO_PAPER = re.compile(r'不(?:必|需(?:要)?|用|須)(?:提供|準備|使用)?紙本|'
                              r'(?:改為|改成|僅用|只用|一律用)電子(?:版|回單|文件)')
SERVICE_TERM = re.compile(
    r'^(?:正式|這次|本次|原)?(?:(?:交接|維護|服務|租用|租賃)(?:文件|說明書|合約)(?:上的?|內的?|的)?)?'
    r'(?:支援條款|維護條款|售後條款|服務(?:條款|契約|合約)|'
    r'租約(?:裡|內)?|租用條件|租賃(?:條款|合約)|設備保固條款)')
SERVICE_TERM_EDIT = re.compile(r'(?:保留|(?:改|換)(?:成|回|為)|寫(?:成|明)?|明列|約定|載明)')
SERVICE_RESPONSE = re.compile(r'答覆|回覆|回應')
SERVICE_REPLACEMENT = re.compile(r'替機|備機|替代(?:設備|機器)|換好|完成更換(?!零件|耗材)|更換(?:設備|器材|整機|本機|$)')
SERVICE_FAULT = re.compile(r'故障|無法運作|停機')
SERVICE_ONSITE = re.compile(r'(?:送到|送達|送抵|送至|交到)現場|現場(?:送達|更換)|到場更換')
SERVICE_OFFSITE = re.compile(r'(?:只|僅|限)(?:能|可)?(?:自行取件|自取|到店取件|店面取件|到門市領取|送(?:到|達|至)門市)')
SERVICE_OTHER_ASSET = re.compile(r'^(?:至於|另外)?(?:另一|其他)(?:台|臺|部|案|間|份)')
SERVICE_EXTRA_APPROVAL = re.compile(r'(?:待|須|需|必須)(?:先)?[^，,。；;]{0,16}(?:核准|批准|同意)(?:後|再|才)')
SERVICE_CAVEAT_LINK = re.compile(r'[ \t]*(?:[,，][ \t]*)?(?:但(?:是)?|不過|惟)?[ \t]*')
SERVICE_NO_REPLACEMENT = re.compile(r'(?:不提供|不送|不給|沒有|無|拒絕提供)(?:任何|另給)?(?:替機|備機|替代設備)')
SERVICE_BLOCK_NO_REPLACEMENT = re.compile(r'^(?:無|沒有)替機(?:的)?方案(?:我方|我們|我)?(?:不能用|不接受|不得採用)$')
SERVICE_ADMIT_NO_REPLACEMENT = re.compile(
    r'^(?:無|沒有)替機(?:的)?方案(?:我方|我們|我)?(?:也可以|也可|亦可|可以用|可以接受|可接受)$')
SERVICE_DAY_LIMIT = re.compile(
    r'(?<![\d.])(?P<count>\d+|[一二兩三四五六七八九十百]+)\s*(?:個)?\s*'
    r'(?P<calendar>工作日|日曆日|曆日|自然日|天|日)(?!期|程|常)')
SERVICE_NEXT_DAY = re.compile(
    r'(?:隔日|隔天|翌日|次日|第二天)\s*(?P<period>早上|上午|中午|下午|傍晚|晚間|晚上)(?:之|以)?前')
SERVICE_CALENDAR_REJECTION = re.compile(
    r'^(?:不能|不得|不要|不可以)(?:寫成|改用|改成|寫作|換成)(?:[一二兩三四五六七八九十百\d]+(?:個)?)?'
    r'(?:日曆日|曆日|自然日)$')
SERVICE_PERIOD_ORDER = {'早上': 0, '上午': 0, '中午': 1, '下午': 2, '傍晚': 3, '晚間': 3, '晚上': 3}
SCOPED_TRADE_EDIT = re.compile(r'請(?:留|保留|列|寫)|務必|須|得|只能|只收|僅限|保留|合約|契約|條款|條文|放進|留下來|寫明|列進')
SCOPED_TRADE_COUNT = r'[0-9零〇一二兩三四五六七八九十百千]+'
SCOPED_FEE_ACTIONS = {
    'reschedule': re.compile(r'改期|延期(?:一次|兩次|三次)'),
    'scene': re.compile(r'換景|更換場景'),
    'pickup_point': re.compile(r'(?:調整|變更|更改|異動|更換).{0,14}上車點|上車點.{0,14}(?:調整|變更|異動)'),
}
SCOPED_FEE_COUNTS = {
    'reschedule': re.compile(rf'改期(?:可以有|至多|最多|可|能|有|免費|免收手續費)*\s*(?P<after>{SCOPED_TRADE_COUNT})\s*次|'
                             rf'(?P<before>{SCOPED_TRADE_COUNT})\s*次(?:免費)?改期'),
    'scene': re.compile(rf'(?:換景|更換場景)(?:可|有|最多|免費)*\s*(?P<after>{SCOPED_TRADE_COUNT})\s*次|'
                        rf'(?P<before>{SCOPED_TRADE_COUNT})\s*次(?:免費)?換景'),
    'pickup_point': re.compile(rf'(?:調整|變更|更改|更換)\s*(?P<before>{SCOPED_TRADE_COUNT})\s*(?:個|處|站)?上車點|'
                               rf'上車點(?:調整|變更|更改|異動)\s*(?P<after>{SCOPED_TRADE_COUNT})\s*(?:站|處|個)'),
}
SCOPED_FEE_NAMES = r'改期費|場務費|手續費|上車點變更費|變更費'
SCOPED_FEE_WAIVER = re.compile(
    rf'免費|免(?:另(?:行)?)?(?:加價|收費|付費|收(?:取)?(?:{SCOPED_FEE_NAMES})?|付(?:{SCOPED_FEE_NAMES})|{SCOPED_FEE_NAMES})|'
    rf'不(?:用|必|另(?:外|行)?)?(?:再)?(?:收(?:取)?|付)(?:{SCOPED_FEE_NAMES})|不(?:再|另(?:外|行)?)加價'
)
SCOPED_FEE_CHARGE = re.compile(
    rf'(?:另(?:外|行)?(?:收(?:取)?|加收)|加收|需(?:收|付)|須(?:收|付)|應付)(?:{SCOPED_FEE_NAMES})|'
    rf'(?:{SCOPED_FEE_NAMES})(?:另外計|另計|另收|照收|須另付)|(?:另行|另外)加價'
)
SCOPED_FEE_TAIL = re.compile(
    rf'^(?:這次|一次|本次|當次|而且|此外|仍|也|且)?\s*(?:{SCOPED_FEE_WAIVER.pattern}|{SCOPED_FEE_CHARGE.pattern})$'
)
SCOPED_FEE_NEGATED_CHARGE = re.compile(r'(?:不|不要|不得|不會|不能|不必|不用|無須|免|別)$')
SCOPED_FEE_MAXIMUM = re.compile(r'最多|至多|只(?:准|限|能)|上限')
SCOPED_PICKUP_RECAP = re.compile(rf'^(?:說好|約定|確認|約好)的(?:是|為)\s*(?P<count>{SCOPED_TRADE_COUNT})\s*站$')
SCOPED_FEE_COMPETITOR = re.compile(r'取消|退費|退款|解約|退租|延期還車')
SCOPED_FULL_ROUTE = re.compile(r'(?:重排|重規劃|更改|改寫成|改成|改為|改|調整)(?:完整的|整條|整段|一條)?路線')
SCOPED_OTHER_ROUTE = re.compile(r'其他路線異動|路線異動(?:另外|另行|另案)(?:討論|議定|確認)')
SCOPED_REWRITE_NEGATION = re.compile(r'不接受|不改|不得|不能|勿|別改|不要|不以|不採|不允許|拒絕|不授權')
SCOPED_WALL_REVIEW = re.compile(r'(?:牆面(?:的)?(?:複查|復查|複檢)|(?:複查|復查|複檢)(?:受潮的)?牆面)')
SCOPED_RAIN_STREAK = re.compile(
    rf'(?:連續(?:下雨|降雨)?|連下|連著(?:下雨|降雨)?)\s*(?P<days>{SCOPED_TRADE_COUNT})\s*(?:天|日)(?:下雨|降雨|雨)?'
)
SCOPED_IMMEDIATE_CLOSE = re.compile(
    r'(?:完工|竣工)(?:的)?(?:當天|當日).{0,22}(?:結案|完成驗收)|(?:看一眼|簡單目視).{0,8}(?:結案|完成驗收)'
)
SCOPED_SIGNOFF_AFTER = re.compile(r'(?:再|才)(?:辦理)?(?:結案|完成驗收|驗收結案)')
SCOPED_PATROL_RECORD = re.compile(r'巡檢(?:紀錄|記錄|表|紀要)')
SCOPED_SHIFT_SIGNATURE = re.compile(r'當班(?:的)?(?:人員|者|班員)?(?:當場)?(?:簽名|簽字|親簽)|由當班(?:人員|者)簽署')
SCOPED_BACKFILL = re.compile(r'(?:每月|月底|月末|事後)(?:再|事後|一次|統一|可|可以|亦可|補做)*補登|事後補登')
SCOPED_TRIAL = re.compile(r'試用(?:期|單|單據)?')
SCOPED_TRIAL_END = re.compile(r'試用(?:期)?(?:到期|期滿|結束|屆滿|告一段落)|期滿|到期')
SCOPED_TRIAL_CONVERSION = re.compile(r'(?:自動|逕行|直接)(?:轉成|轉為|轉簽|轉)(?:正式|長期|按月|月|季|年)?(?:租約|租賃|租用|租)')
SCOPED_TRIAL_DENIED = re.compile(r'(?:不(?:會|得|能)?|不得|不可|禁止|不接受|不會直接|不能直接)\s*$')
SCOPED_PRINT_SCOPE = re.compile(r'(?:只|僅)(?:限|能)|不得超過|最多|這批|本批|本次|這次|授權')
SCOPED_PRINT_RELATED = re.compile(r'印刷|印製|印行|加印|追加印量')
SCOPED_PRINT_COUNT = re.compile(
    rf'(?:印刷|印製|印行)(?:授權|張數|數量|本次|本批|這批|限|至多|最多|僅限|不得超過|不超過)*\s*(?P<after>{SCOPED_TRADE_COUNT})\s*張|'
    rf'(?P<before>{SCOPED_TRADE_COUNT})\s*張(?:的)?(?:印刷|印製|印行)'
)
SCOPED_REPRINT = re.compile(r'加印|再印|追加印量')
SCOPED_REPRINT_WRITTEN = re.compile(r'書面(?:的)?(?:同意|許可|核准|批准)|(?:以|用)書面(?:確認|授權|核可)')
SCOPED_REPRINT_NEED = re.compile(r'須|要先|得|應|必須|才|方可|需|另行取得')
SCOPED_REPRINT_OPEN = re.compile(
    r'(?:可(?:以)?|允許|准)(?:自由|逕行|直接|自行)(?:加印|再印|追加印量)|'
    r'(?:加印|再印|追加印量)(?:不需(?:要)?|不用|不必|無須|免)(?:再|另行)?(?:取得|等)?(?:書面)?(?:同意|核准|許可)'
)
SCOPED_WARRANTY_EXTENSION = re.compile(r'延長(?:原有|原本的?|既有)?保固|保固(?:一律|可|再|自動)?延長')
SCOPED_WARRANTY_OUTAGE = re.compile(r'停機|停擺|中止運作')
SCOPED_TRADE_CONDITION_INTRO = re.compile(
    r'(?:如果|倘若|若)(?=(?:(?:日後|之後|未來)?(?:需要|需|要|有)?(?:加印|再印|追加印量)|停機|停擺|中止運作))'
)
SCOPED_WARRANTY_CONSEQUENT = re.compile(r'^(?:則|就|才|即)(?:要|須|應|可|會)?')
SCOPED_WARRANTY_THRESHOLD = re.compile(
    rf'(?:停機|停擺|中止運作)(?:時數|時間)?\s*(?:超過|逾|達|達到|至少|滿)\s*'
    rf'(?:(?P<half>半天|半日)|(?P<number>{SCOPED_TRADE_COUNT})\s*(?:個)?(?P<unit>小時|鐘頭|天|日))'
)

TRADE_REQUIRE = re.compile(r'只限|僅限|須|必須|不得|得寫明|得限定|要寫|為條件|至少|不可|不能|應')
TRADE_UNCERTAIN = re.compile(r'尚待|待(?:確認|討論)|有機會|有可能|可能|請(?:問|確認是否)|不一定|另議|再議|尚未確定')
TRADE_REPORTED = re.compile(r'^(?:對方|廠商|店家|窗口|客服|師傅)(?:之前|先前|上次|曾經|曾|也)?(?:提過|談過|有提|說過)')
TRADE_DELIVERY = r'(?:交貨|到貨|收貨|送達|貨到|交付|交收)'
SIGNED_DELIVERY_DESTINATION = re.compile(
    r'(?:送到|送達|送至|交到|交給|交由|交至|交付給|遞交給)'
    r'(?P<recipient>[^,，。；;]{0,22}?(?:櫃[台檯臺]|收發室|管理室|接待處|值班人員|收貨人員|收件組))'
)
DELIVERY_SIGNATURE = re.compile(r'(?:並|且|再|也)?(?:由對方|由收件人|由收貨人)?(?:須|需|請|要)?(?:當面)?(?:簽名|簽字|簽認|簽收)')
DELIVERY_NO_SIGNATURE = re.compile(r'(?:但|且|也)?(?:不用|不必|無須|毋須|不需(?:要)?|免)(?:當面)?(?:簽收|簽名|簽字|簽認)')
DELIVERY_DROP = re.compile(r'(?:放(?:置)?(?:在|到|至)?|留在|擱在)'
                           r'(?P<place>[^,，。；;]{0,24}(?:置物架|貨架|代放區|門口|入口|門邊))')
DELIVERY_DROP_DENIAL = re.compile(r'(?:不得|不能|不可|不准|不要|請勿|不以)(?:直接|先)?$')
DELIVERY_DROP_INVALID = re.compile(r'(?:不算(?:是)?|不視為|不能算|不當作)(?:已)?(?:完成)?(?:交付|交貨|送到|送達|簽收)')
DELIVERY_DROP_ACCEPTED = re.compile(r'(?:即可|就好|便可|也算(?:送達|交付)|算(?:送達|交付)|視為(?:送達|交付))$')
SETTLE_POST_DELIVERY = re.compile(rf'{TRADE_DELIVERY}(?:之後|以後|後|完成後)')
SETTLE_ONCE = re.compile(r'(?:一次|單筆|一次性).{0,8}(?:結清|付清|付款|支付|清償)')
SETTLE_RELEVANT = re.compile(r'付款|付清|結清|訂金|定金|款項|分期|期款')
SETTLE_ALTERNATE = re.compile(r'分(?:期|[二兩三四五六七八九十\d]+期)|按月付款|(?:先付|先收|預付).{0,16}(?:訂金|定金|款)|'
                              rf'{TRADE_DELIVERY}前.{{0,18}}(?:付款|付清|結清|先付|付訂金)')
TRADE_WEIGHING = re.compile(rf'(?:{TRADE_DELIVERY}|到場|現場)(?:當(?:日|場)|時)?(?:請|須|會|一同|一起|立刻|共同|先)*過磅')
TRADE_ACTUAL_WEIGHT = re.compile(r'(?:按|以|依)(?:實重|實際重量|過磅重量|磅單重量)(?:計費|結帳|核算|計算|為準)?')
TRADE_WEIGHT_ESTIMATE = re.compile(r'(?:按|依|以)(?:[^，,。；;]{0,10})(?:預填|預估|估算|單上預填)(?:重量|數字)(?:計費|結帳|計算)?')
TRADE_RECEIVED_QUANTITY = re.compile(
    r'(?:按|依|以)(?:每次)?(?:實收|實到|實際(?:收到|收貨|驗收|到貨|入庫|交付))(?:的)?'
    r'(?P<unit>件數|袋數|瓶數|箱數|盒數|份數|包數|數量)(?:為準)?(?:結算|結帳|計費|核算|計算|計)')
TRADE_QUANTITY_NEGATED = re.compile(r'(?:不(?:會|再|得|能|可)?|不用|毋須|無須|禁止|拒絕)$')
TRADE_QUANTITY_ONLY = re.compile(r'只(?:接受|允許|限|能|准|可)|僅(?:能|可|限)')
TRADE_FIXED_PACKAGE = re.compile(r'固定(?:整)?箱價|整箱固定價|固定整包價')
BOX_LOSS_BASIS = re.compile(r'(?:按|依)(?:整)?箱(?:認定遺失|判定遺失|視為遺失|作(?:為)?遺失處理)')
INSPECT_GOODS = r'(?:清點|核對|點收|查驗|檢查|驗收)(?P<goods>[^,，。；;]{2,30}?)'
TRADE_SIGNOFF = r'(?:簽認|簽收|簽字|簽名)'
INSPECTION_BEFORE_SIGNOFF = re.compile(
    rf'{INSPECT_GOODS}(?:完成|之後|後)?(?:[,，]\s*)?(?:再|才(?:能|可|會)?)(?:由(?:雙方|我方))?{TRADE_SIGNOFF}$'
)
SIGNOFF_BEFORE_INSPECTION = re.compile(rf'{TRADE_SIGNOFF}(?:之後|後)?(?:[,，]\s*)?再{INSPECT_GOODS}$')
INSPECTION_ONSITE = re.compile(r'當場|現場|當面')
RETURN_TOGETHER = re.compile(r'(?:交回|歸還|交收)時.{0,12}(?:一起|共同|一同|雙方)')
CONTRACT_CHANGE = r'(?:變更|更換|替換|調換|換|改用|改)(?P<item>車型|車輛型號|機種|型號|材質|規格|品項|款式|尺寸|顏色)'
CHANGE_APPROVAL = (r'(?:取得|獲得|經(?:過)?)(?P<approver>[^,，。；;]{1,16}?)(?:的)?'
                   r'(?P<form>書面|口頭)?(?:同意|核准|批准)')
CONSENT_BEFORE_CHANGE = tuple(re.compile(pattern) for pattern in (
    rf'{CONTRACT_CHANGE}(?:之前|以前|前)(?:必須|須|需|得|應|要)?(?:先)?{CHANGE_APPROVAL}',
    rf'{CHANGE_APPROVAL}(?:之後|以後|後)?(?:[,，]\s*)?(?:才(?:能|可(?:以)?|會)?|方可)(?:由[^,，。；;]{{1,14}}?)?{CONTRACT_CHANGE}',
))
NOTIFY_ONLY_DENIED = re.compile(r'(?:不能|不得|不可|不要|不可以|不准)(?:只|僅)(?:要|先|提前)?(?:告知|通知)')
NOTIFY_ONLY = r'(?:只要|僅需|只需)(?:先|提前)?(?:告知|通知)'
NOTIFY_ONLY_ALLOWED = re.compile(rf'{NOTIFY_ONLY}|(?:告知|通知).{{0,12}}(?:即可|便可|就好)')
NOTIFY_ONLY_ALTERNATIVE = re.compile(rf'(?:或者|或是|或|不然){NOTIFY_ONLY}')
TRADE_FIXED_PACKAGE_DENIAL = re.compile(
    r'(?:不(?:得|能|會)?(?:同意|接受|採用|使用|按|依|用|先收|預收|收取|收)(?:先收|預收)?|拒絕(?:先收|預收)?|排除)$')
TRADE_FIXED_PACKAGE_RETAINED = re.compile(r'(?:不(?:必|會)?拒絕|不反對|不排除|無須排除)(?:先收|預收)?$')
TRADE_FIXED_PACKAGE_EXCLUDED = re.compile(r'^(?:暫時|目前|本次)?不(?:再)?(?:適用|採用|收取|先收)$')
TRADE_FIXED_PACKAGE_CHARGED = re.compile(r'(?:先收|預收|照收|收取|按|依|以)$')
TRADE_REFUND_DEPOSIT = re.compile(r'押金|保證金')
TRADE_DEPOSIT_REPAYMENT = r'(?:退款|退回|退還|退刷|刷退|退至|退到|返還)'
TRADE_DEPOSIT_REFUND = re.compile(TRADE_DEPOSIT_REPAYMENT)
TRADE_DEPOSIT_ORIGINAL = re.compile(
    rf'原路{TRADE_DEPOSIT_REPAYMENT}|{TRADE_DEPOSIT_REPAYMENT}(?:回|到|至|給)?'
    r'原(?:本)?(?:付款(?:方式|管道|卡片?|帳戶)|刷卡|信用卡|卡片?)')
TRADE_DEPOSIT_ALTERNATE = re.compile(
    r'(?:改給|改為|換成|折抵)(?:其他帳戶|現金|購物金|折價券|抵用券)|'
    rf'{TRADE_DEPOSIT_REPAYMENT}(?:至|到|給)?(?:其他帳戶|另一張卡|現金)')
TRADE_DEPOSIT_WITHHELD = re.compile(rf'(?:不(?:予|會|再)?|拒絕|禁止)(?:原路)?{TRADE_DEPOSIT_REPAYMENT}')
TRADE_DEPOSIT_RETURN = re.compile(r'歸還|交還|交回|還件')
TRADE_DEPOSIT_SAME_DAY = re.compile(r'當天|當日|同日')
TRADE_DEPOSIT_LATE = re.compile(r'次日|隔日|隔天|翌日|次工作日|下一個工作日|[兩二三四五六七八九\d]+(?:個)?(?:工作日|天|日)後')
RETIRE_RECORD_EVENT = re.compile(r'(?P<event>成稿|定稿|交件|交稿|驗收|交付)(?:起|後|(?:之)?日(?:起)?)')
TRADE_DAY_COUNT = r'[一二兩三四五六七八九十百\d]+'
RETIRE_RECORD_DAYS = re.compile(rf'(?P<days>{TRADE_DAY_COUNT})(?:個)?(?P<unit>工作日|天|日)(?:以?內)?')
RETIRE_RECORD_ACTION = re.compile(r'刪除|清除|銷毀|留存|保留|保存')
RETIRE_RECORD_DOCUMENT = re.compile(r'錄音原檔|錄影原檔|掃描原檔|錄音檔|影像檔|逐字稿|文字稿|原音|原始檔案|音檔|檔案|備份')
RETIRE_RECORD_BOUND = re.compile(r'以?內|最遲|最晚|限於|限定')
TRADE_WARRANTY = re.compile(r'保固|保修|保證維修')
TRADE_WARRANTY_COVER = re.compile(r'含|涵蓋|列入|納入|適用|保固內|負責修理|負責維修')
TRADE_WARRANTY_EXCLUDE = re.compile(r'不(?:含|涵蓋|包含|在|列入|納入|適用|負責)|排除在外|不予維修')
TRADE_FAILURES = tuple((key, re.compile(pattern)) for key, pattern in (
    ('rain_swelling', r'(?:遇雨|淋到雨|雨淋|淋雨|遭雨淋|遭雨)(?:後|時|而|造成|致|受潮)?膨脹'),
    ('water_leak', r'滲水|漏水'), ('surface_crack', r'表面開裂|表層裂開|外觀裂紋'),
    ('delamination', r'脫層|起層|表層剝落'),
))
TRADE_CANCEL_EVENT = re.compile(r'停班(?:或|及|和)?停課|政府公告停班|主管機關公告停課')
TRADE_CANCEL_WINDOW = re.compile(rf'(?:提前|前)(?P<days>{TRADE_DAY_COUNT})(?:個)?工作日')
TRADE_CHECKIN_WINDOW = re.compile(
    r'入住(?:日)?前\s*(?P<days>\d+|[一二兩三四五六七八九十百]+)\s*(?:個)?\s*'
    r'(?P<unit>工作日|日曆日|曆日|天|日)(?P<later>\s*(?:以後|之後|過後|後|起))?')
TRADE_CHECKIN_FULL_REFUND = re.compile(r'全額退(?:款|費)|全退')
TRADE_CHECKIN_REDUCED_REFUND = re.compile(
    r'不(?:得|可|會|能|予)(?:全額退(?:款|費)|全退)|不退款|不退房費|不予退款|'
    r'(?:只能|僅(?:可|能)?|只(?:可|能)?)退(?:還)?(?:回)?(?:半額|一半|部分)|(?:扣除|扣掉)(?:一半|手續費|部分房費)')
TRADE_CANCEL_PARTY = re.compile(r'(?P<party>主辦方?|我方|我們|承租方|租借人|租借方|出租方|供應方|場館)(?=遇|因|在|若|得|可)')
TRADE_CANCEL_FREE = re.compile(r'免費取消|無費用取消|無償取消|免(?:付|收)(?:任何)?取消費|取消.{0,30}全額退(?:款|費)|取消不收費')
TRADE_CANCEL_CHARGE = re.compile(r'(?:仍|還)?(?:須|要|必須|需要|會)(?:付|支付|收取|先付)取消費|取消費照收|取消.{0,14}僅退')
TRADE_OFFICIAL_ROAD_CLOSURE = re.compile(
    r'(?:官方|政府|主管機關|交通局|公路局|警方)(?:(?:公告|宣布|通告|發布|實施))?(?:封路|道路(?:已)?封閉)')
TRADE_ROAD_CLOSURE_LIFTED = re.compile(r'^(?:管制)?(?:解除|解封|結束)(?:之後|以後|後|才)')
TRADE_FEE_WAIVER_REFUSED = re.compile(
    r'(?:不(?:會|再)?(?:提供|允許|接受)|拒絕)(?:免費改期|免手續費改期|免罰取消)|不免費改期|不免罰取消')
TRADE_RESCHEDULE = re.compile(r'改期|改約|變更(?:日期|訂房日期|預約日期)')
TRADE_RESCHEDULE_WAIVER = re.compile(r'免費|免(?:付|收)?(?:手續費|改期費|費用)|不(?:另)?收(?:手續費|改期費|費用)')
TRADE_RESCHEDULE_CHARGE = re.compile(
    r'(?:須|需要|要|會|應)(?:付|繳|收|收取)(?:手續費|改期費)|(?:手續費|改期費)(?:另計|照收)|'
    r'不(?:予)?免(?:除)?(?:手續費|改期費)')
TRADE_CONFIRM_WAIVER = re.compile(r'^請(?:先)?(?:確認|告知|回覆|問)(?:能否|可否|是否)')
TRADE_RAIN_TRIGGER = re.compile(r'雨天|遇雨|降雨|下雨|因雨')
TRADE_RAIN_NEGATED = re.compile(r'非雨天|不是雨天|不下雨|(?:沒有|沒|未)下雨|(?:沒有|未)降雨')
TRADE_RAIN_NOTICE = re.compile(rf'提前(?P<days>{TRADE_DAY_COUNT})(?:個)?(?P<unit>工作日|天|日)')
TRADE_RAIN_WAIVER = re.compile(r'免罰取消|取消免罰|取消不(?:另)?收(?:費|違約金|罰金)')
TRADE_RENT_DIFFERENCE = re.compile(r'(?:追補|補繳|補付|補收|另收|補)(?:租金|租用費)差額')
TRADE_RENT_DIFFERENCE_DENIAL = re.compile(r'(?:不得|不能|不可|毋須|不須|不用|不必|不(?:會|再)?)(?:被|再)?$')
TRADE_SUBSTITUTION = re.compile(r'(?:更換|調換|換|變更|改)(?P<attribute>口味|款式|規格|尺寸|顏色|配色)')
TRADE_SUBSTITUTION_NEGATED = re.compile(r'(?:不(?:再|會|需|須|得|能|要)?|禁止|拒絕|無(?:須|需)|不用|毋須)$')
TRADE_SUBSTITUTION_PHASE = re.compile(r'(?P<phase>裝盒|包裝|出貨|備貨)(?:之)?(?P<when>前|後)')
TRADE_SUBSTITUTION_OPTION = re.compile(
    r'(?:退掉|退回|取消|不買|不收)(?:受到?影響的|受替換的|被替換的|變更的)(?P<unit>盒數|份數|件數|數量)')
TRADE_BUYER_CHOICE = re.compile(
    r'(?:由|讓|給)(?:我方|我們|我|買方|顧客)(?:自行|先行)?(?:選擇|決定)|'
    r'(?:我方|我們|我|買方|顧客)(?:可(?:以)?|有權)(?:選擇|決定)')
TRADE_SUBSTITUTION_FORCED = re.compile(
    r'(?:直接|一律|自動|自行|不經.{0,8}同意)(?:更換|替換|換成|換|調換)')
TRADE_SUBSTITUTION_REQUIRED = re.compile(r'須|必須|需|得|要|應|只能|僅限')
TRADE_SHORTAGE = re.compile(r'缺貨|無法供貨|無法供應|售罄')
TRADE_REFUND = re.compile(r'退款|退費|退回款項')
TRADE_NO_REFUND = re.compile(r'不退款|不退費|不退回款項|(?:不得|不能|不可)退款|退款不適用')
TRADE_CHANGE_ITEM = re.compile(r'代換|替換|換貨|換品|其他品項|別的品項|換成|改菜|換菜|替代品')
TRADE_FORCED_REPLACEMENT = re.compile(r'一律|自動|不經(?:買方|顧客|住戶|對方)?同意|店家自行')
TRADE_CONSENT = re.compile(r'(?:自行決定|同意後|同意才|確認後|選擇是否|由.{1,14}決定)(?:是否)?')
TRADE_MANUAL_RENEW = re.compile(r'(?:手動|人工)(?:辦理|重新)?(?:續租|續約|續訂|重租|展延)')
TRADE_MANUAL_REQUIRE = re.compile(r'(?:只(?:能|可)?|僅(?:能|可)?|必須|須|需|應|要|得)(?:由[^，。]{1,10})?$')
TRADE_AUTO_RENEW = re.compile(r'(?:自動|逕行)(?:續租|續約|續訂|展延|延期)')
TRADE_AUTO_RENEW_DISABLED = re.compile(r'(?:不(?:會)?(?:預設|設定|啟用)|(?:一律)?不(?:會)?|關閉|停用|取消)(?:選項|設定)?$')
TRADE_AUTO_RENEW_DISABLED_AFTER = re.compile(r'^(?:功能|選項|設定)?(?:已|會|須|應)?(?:關閉|停用|不啟用)$')
TRADE_AUTO_RENEW_NOT_DISABLED = re.compile(
    r'(?:(?:不(?:會|敢|能|可|必|再|用|需要)?|無(?:須|需)|未(?:曾|必)?)(?:再|先)?(?:禁止|關閉|停用|取消)'
    r'|(?:解除|撤銷|撤回|取消)(?:對|了)?(?:禁止|限制))(?:設定|選項)?$')
TRADE_AUTO_RENEW_BAN_NOUN = re.compile(r'^(?:的)?(?:禁令|限制|禁止規定|禁止條款)')
TRADE_AUTO_RENEW_ACTIVE = re.compile(r'(?:到期|期滿|[會將]|直接)(?:就|即|時)?$')
TRADE_RENEW_CYCLE = re.compile(r'每(?:個)?(?P<cycle>月|季|年|期)')
TRADE_OTHER_SCOPE = re.compile(r'^(?:而|至於|另談)?(?:另外一|另一|其他)(?:批|件|套|組|案|機種|方案|商品|產品|批次)|^另案')

REMEDY_EVENTS = tuple((kind, re.compile(pattern)) for kind, pattern in (
    ('misprint', r'(?:印錯|誤印)(?:已)?確認(?:過)?的(?P<subject>[^，,。；;]{2,22})$'),
    ('ordinary_failure', r'自然故障|正常(?:使用|操作).{0,10}故障'),
    ('missing_pages', r'缺頁|漏印.{0,4}頁'),
    ('misaligned_cut', r'裁歪|裁切(?:瑕疵|不正|偏斜)'),
    ('late_delivery', r'(?:未|沒)(?:能|有|在)?.{0,22}(?:送達|交貨)|送不到|交不了貨|延遲(?:送達|交貨)'),
    ('joint_crack', r'(?P<subject>[^，,。；;]{2,14}?接縫).{0,26}裂開'),
    ('surface_detachment', r'(?P<subject>(?:左側|右側|前側|後側|上側|下側)?'
                           r'(?:封邊|封條|膠條|貼膜|貼皮|木皮|標籤|塗層|表層|飾板))(?:脫落|剝落|剝離)'),
    ('rain_cancellation', r'(?:因雨|雨天|降雨|下雨).{0,20}取消'),
    ('venue_cancellation', r'(?P<subject>場地方?|場館|主辦方|主辦單位)(?:正式)?'
                           r'(?:宣布|公告|通知)(?:當次|該次|本次)?(?:活動|場次|課程)?取消'),
    ('manufacturing_defect', r'(?P<subject>[^，,。；;]{2,12}?)出廠瑕疵'),
    ('specification_mismatch', r'(?P<subject>[^，,。；;]{2,14}?)(?:不符合|不符)(?:已)?確認(?:過)?(?:的)?規格'),
))
REMEDY_ACTIONS = tuple((kind, re.compile(pattern)) for kind, pattern in (
    ('reprint', r'重印|重新印製'), ('reship', r'補寄|重新寄送'), ('remake', r'重做|重新製作'),
    ('exchange', r'換貨|換新|更換|整包換|換(?:同等級|那一片|一片)|(?:提供|換用)同等級替代'),
    ('refund', r'退款|退費|退還|退回|退現金|(?:全額|一半|半額)退|退(?:一半|半額)'),
    ('credit', r'折抵|抵用券|購物金|轉作下一(?:場|堂|輪|期|次)(?:的)?費用'),
))
REMEDY_WINDOW = re.compile(rf'(?P<anchor>取件|收到貨|收貨|交貨|交付|送達|到貨)(?:後)?'
                          rf'(?P<count>{TRADE_DAY_COUNT})(?:個)?(?P<unit>工作日|天|日|週|星期)內')
REMEDY_DEADLINE = re.compile(r'(?P<day>(?:本|這|下)?(?:週|星期)[一二三四五六日天])(?P<period>早上|上午|中午|下午|晚間|晚上)?')
REMEDY_REQUEST = re.compile(r'必須|一定要|須|要(?:能|負責|自付|免|全額)|需要|請|得以|就能|可以?|能當天|不收|免(?:運|工料費)')
REMEDY_SUPPLIER = r'店家|貴店|印刷廠|貴廠|廠商|供應商|供應方'
REMEDY_CUSTOMER = r'承租(?:方|人)|租方|買家|買方|顧客|我方|本隊|消費者|租客'
REMEDY_PARTIES = rf'{REMEDY_SUPPLIER}|{REMEDY_CUSTOMER}|主辦(?:方|單位)|場地(?:管理)?方|參加者|攤主|攤商'
REMEDY_PARTY = re.compile(rf'(?:由|請由)?(?:{REMEDY_SUPPLIER})(?=要|須|需|得|負責|負擔|承擔)')
REMEDY_CANCEL_PARTY = re.compile(r'主辦(?:方|單位)|參加者|買家|顧客|攤主|攤商')
REMEDY_CANCEL_TARGET = re.compile(rf'(?:向|跟|通知|告知)(?:{REMEDY_CANCEL_PARTY.pattern})')
REMEDY_REFUND_PAYER = re.compile(rf'(?P<party>{REMEDY_PARTIES})(?:(?:要|必須|須|需|會|應|將|負責|全額|全數)\s*)*'
                                 r'(?=退(?:款|費|還|回|給))')
REMEDY_REFUND_RECIPIENT = re.compile(rf'(?:給|予|匯給|退給)\s*(?P<party>{REMEDY_PARTIES})')
REMEDY_SOURCE_ATTRIBUTION = re.compile(r'^(?!(?:我|我們|我方|本方|本隊|請|麻煩))[^\W\d_]{2,16}?(?:建議|提議|表示|提到|希望|聲稱)')
REMEDY_AUTHORED_LEAD = re.compile(r'^(?:我方|我們|本方|本隊|我)(?:請求|要求|希望|主張)(?:若|如果|如有|有)?')
REMEDY_PROPOSED_BY_OTHER = re.compile(rf'(?:{REMEDY_PARTIES}|對方)(?:曾|先前|之前)?(?:提議|建議|表示可考慮|聲稱)')
REMEDY_MATERIAL_COST = r'材料費|工料費|(?:紙張|油墨|墨水)(?:[和與及、](?:紙張|油墨|墨水))*(?:成本|費用)'
REMEDY_FEE_CONTINUATION = re.compile(rf'^(?:來回運費|往返運費|回寄運費|寄回運費|補寄運費|重印工料(?:費)?|換貨運費|'
                                     rf'工料(?=另計|另收|加收)|{REMEDY_MATERIAL_COST})')
REMEDY_FEE_REFERENCE = re.compile(r'^(?:同案(?:的)?|該次(?:的)?|上述(?:的)?)')
REMEDY_FEE_SENTENCE = re.compile(r'[^\S\n]*[。.]\s*')
REMEDY_REFUND_DEDUCTION = re.compile(r'^(?:但|惟|不過)?(?:會|將|須|需|仍)?(?:先)?(?:扣除|扣掉|扣下|扣收)(?=.{1,24}(?:費|成本|元|成|%|％))')
REMEDY_MATERIAL_PAYER = re.compile(rf'(?:{REMEDY_MATERIAL_COST})(?:則|仍)?(?:由|須由|得由)'
                                   rf'(?:{REMEDY_CUSTOMER})(?:支付|負擔|承擔|自付)')
REMEDY_MONEY = re.compile(r'當次租金|攤費|場租|押金|貨款|訂金|鐘點費|場次費|服務費')
REMEDY_NEXT_SESSION_CREDIT = re.compile(
    r'(?:折抵|抵扣|轉作|轉至)(?:到|至|作為)?下一(?:場|堂|輪|期|次)|'
    r'下一(?:場|堂|輪|期|次).{0,8}(?:折抵|抵用)')
REMEDY_INLINE = re.compile(r'(?P<trigger>.+?)(?:就|則|便)(?P<body>.+)$')
REMEDY_EVENT_NEGATION = re.compile(r'(?:並無|並未|沒有|未有|沒有發生|沒發生|無|未出現)\s*$')
REMEDY_REFUSAL = re.compile(r'(?:不予|不會|不再|沒辦法|不能|不得|無法|拒絕|不)'
                            r'(?:當天|同日|立即|免費|無償|免(?:工料費|運)){0,3}'
                            r'(?=重印|補寄|重做|換貨|更換|換新|換同等級|退款|退費|退還|退回|提供同等級|折抵|抵扣|轉作)')
REMEDY_REPLACEMENT = re.compile(r'(?:換(?:成|用)?|提供)(?:同等級|相同等級)(?:的)?(?:替代)?(?P<asset>[\u3400-\u9fff]{2,14})$')
REMEDY_SELLER_PAYS = re.compile(r'(?:廠商|店家|貴店|貴廠|供應商|供應方)(?:要|須|需|應|自行|自己|來)?(?:負責|負擔|承擔|自付|支付)')
REMEDY_BUYER_PAYS = re.compile(r'(?:運費|寄回|回寄|換貨).{0,10}(?:由|須由|得由)(?:買家|顧客|我方|本隊|本店|消費者)(?:負擔|支付|自付)|'
                              r'(?:買家|顧客|我方|本隊|消費者)(?:要|須|需)?(?:自付|負擔|支付).{0,8}運費')
REMEDY_CHARGE = re.compile(r'另計|另收|加收|照原(?:單)?價|須付(?:費|款)|自費')


@dataclass(frozen=True)
class Constraint:
    kind: str
    key: str
    source: str
    label: str
    value: object = None
    access_action: str | None = None
    bound_document: str | None = None


@dataclass(frozen=True)
class ContractTerm:
    name: str
    subject: str | None = None


@dataclass(frozen=True)
class ReturnTerm:
    action: str
    resource: str
    party: str | None
    deadline: str | None
    entire_batch: bool = False
    prohibited: tuple[str, str | None] | None = None


@dataclass(frozen=True)
class SiteAccess:
    mode: str
    place: str
    actor: str
    operation: str
    tentative: bool


@dataclass(frozen=True)
class Disclosure:
    document: str
    recipient: str | None
    action: str
    limited: bool = False
    place: str | None = None


@dataclass(frozen=True)
class PanelRestriction:
    panel: str
    forbidden: str
    schedule_control: tuple[str, str] | None = None
    allowed_read: Disclosure | None = None


@dataclass(frozen=True)
class LicenseUse:
    mode: str
    purposes: frozenset[str]
    asset: str | None = None
    cap: int | None = None
    tentative: bool = False
    party: str | None = None
    placement: bool = False
    location: str | None = None
    valid_until: str | None = None
    transaction: str | None = None

    @property
    def literal(self):
        return any(purpose.startswith('literal:') for purpose in self.purposes)

@dataclass(frozen=True)
class TradeTerm:
    kind: str
    condition: str | None = None
    limit: int | None = None
    document: str | None = None
    party: str | None = None
    before: str | None = None
    unit: str | None = None


@dataclass(frozen=True)
class DeliveryWindow:
    activity: str
    minutes: tuple[int, int] | None
    days: str | None
    period: str | None
    staffed_desk: bool
    guard_refuses_outside: bool


@dataclass(frozen=True)
class PaymentCheckpoint:
    stage: str
    checks: frozenset[str]
    inspection_days: int | None = None
    retained_percent: int | None = None


@dataclass(frozen=True)
class ServiceDeadline:
    action: str
    unit: str
    due: int
    onsite: bool = False
    calendar_excluded: bool = False
    replacement_required: bool = False


@dataclass(frozen=True)
class DeliveryReceipt:
    recipient: str
    excluded_dropoff: str | None


@dataclass(frozen=True)
class InspectionSignoff:
    goods: str
    onsite: bool


@dataclass(frozen=True)
class ChangeConsent:
    item: str
    approver: str
    written: bool


@dataclass(frozen=True)
class Remedy:
    event: str
    subject: str
    actions: frozenset[str]
    windows: tuple[tuple[str, int | str, str], ...]
    scope: frozenset[str]
    fees: frozenset[str]
    payer: str | None = None
    refund_item: str | None = None
    recipient: str | None = None
    replacement: str | None = None
    inverted: bool = False
    tentative: bool = False
    refused: bool = False


def _norm(text):
    return unicodedata.normalize('NFKC', text).strip()


def _clauses(text, *, draft=False, resume_after=()):
    """Separate user-authored statements and retain their unmodified source fragments."""
    # A pasted quote can span several lines. Mask it before finding lines so
    # its internal newlines and punctuation cannot create user statements.
    protected = QUOTES.sub(lambda match: 'x' * len(match[0]), text)
    padding = ' \t、，,。；;'
    boundaries = iter(sorted(resume_after))
    resume = next(boundaries, len(text) + 1)
    for line_span in LOGICAL_LINE.finditer(protected):
        line = text[line_span.start():line_span.end()]
        if re.match(r'^\s*[>＞]', line):
            continue
        reported = REPORT_START.search(line)
        past_preference = False
        old_draft = bool(re.match(r'^\s*[【\[](?:原稿|舊草稿|引文)[】\]]', line))
        start = 0
        for separator in [*CLAUSES.finditer(line_span[0]), None]:
            if separator and separator['coordinated']:
                prefix = _norm(line[start:separator.start()])
                following_boundary = re.search(r'[。；;！？!?]', line[separator.end():])
                if (REPORTED.search(prefix) or CLAUSE_CONDITION_INTRO.match(prefix)
                        or USER_INQUIRY.search(prefix) or FEASIBILITY_INQUIRY.search(prefix)
                        or PAST_ROUTINE.match(prefix) or HISTORICAL.match(prefix)
                        or (following_boundary and following_boundary[0] in '！？!?')):
                    # Within a report, condition or question the connector shares the same scope.
                    continue
            if (separator and separator[0].strip() in {'也', '亦'}
                    and EVENT_EMPTY_COORDINATION.fullmatch(_norm(line[start:separator.start()]))):
                continue
            if separator and separator[0] in {',', '，', '也', '亦', '並', '並且', '而且'}:
                attribution = REPORTED.match(line[start:separator.start()].lstrip())
                continuation = separator.end() if separator[0] in {',', '，'} else separator.start()
                # An additive clause can continue the reported advice without changing the speaker.
                if attribution and attribution['public_advice'] and PUBLIC_ADVICE_CONTINUATION.match(line[continuation:].lstrip()):
                    continue
            if separator and separator[0] in {'但','不過'} and FEE_SPLIT.search(line[start:separator.start()]):
                continue
            stop = separator.start() if separator else len(line)
            raw = line[start:stop]
            source = raw.strip(padding)
            position = line_span.start() + start + len(raw) - len(raw.lstrip(padding))
            start = separator.end() if separator else stop
            while resume <= position:
                reported = False
                past_preference = False
                resume = next(boundaries, len(text) + 1)
            if not source or old_draft:
                continue
            # A reply can be the event the user is waiting for, rather than reported authority.
            authored_wait = (_waiting_step(source) or EVENT_REPAIR_REPLY_BEFORE.fullmatch(_norm(source))
                             or _waits_for_work_reply(_norm(source)))
            quote = QUOTES.search(source)
            quoted_example = (quote and not source[quote.end():].strip()
                              and QUOTED_EXAMPLE_INTRO.fullmatch(source[:quote.start()]))
            quoted_report = quote and (quoted_example or re.search(
                r'註記|附註|提醒|引述|轉述|內規|同事意見|自己的意見|原說明|只是.{0,12}意見', source))
            attributed = STATED_QUOTE.match(source)
            if attributed and not authored_wait and not USER_VOICE.match(attributed[0]):
                # Trailing user text after the quotation is its own source.
                quote = QUOTES.search(source,attributed.end())
                suffix = source[quote.end():] if quote else ''
                tail = suffix.strip()
                if not tail or not USER_VOICE.match(tail):
                    reported = True
                    past_preference = False
                    continue
                position += quote.end() + len(suffix) - len(suffix.lstrip())
                source = tail
            if ((not authored_wait and (REPORTED.search(source) or ACCESS_ATTRIBUTION.match(source) or quoted_report
                                        or (BUDGET_REPORTED_OFFER.match(source) and CAP.search(source))))
                    or HISTORICAL.search(source) or REPORTED_HISTORY.search(source)):
                if (separator and separator[0].startswith(('。', '！', '!'))
                        and HISTORICAL.match(source) and OWN_ESTIMATE_CORRECTION.search(source)):
                    reported = past_preference = False
                    continue
                if (HISTORICAL.match(source) and REPORTED_REVOCATION.search(QUOTES.sub('引述', source))
                        and not _question_after(text, (source, source, position)) and not QUESTION.search(source)):
                    reported = past_preference = False
                    continue
                # The rest of a directly reported question ends at sentence
                # punctuation. Later user sentences have their own speaker.
                attribution = REPORTED.search(source)
                if (separator and separator[0][0] in '。！？!?'
                        and attribution and not quoted_report
                        and EVENT_REPORTED_QUESTION.match(source[attribution.end():].lstrip())):
                    reported = past_preference = False
                    continue
                reported = True
                past_preference = bool(not quoted_report and not REPORTED.search(source) and PAST_PREFERENCE.match(source))
                continue
            if (reported and separator and separator[0].startswith(('。', '！', '!'))
                    and REPORTED_REPLY_DIRECTIVE.fullmatch(source)):
                reported = False
                past_preference = False
                continue
            if reported and not (USER_VOICE.match(source) or re.match(r'^(?:我|現在|本次|這次|只能|只准|僅許)', source)
                                 or (past_preference and not QUOTES.search(source) and CURRENT_DISCUSSION_DECISION.match(source))):
                continue
            if source.startswith('我說') and re.search(r'是說(?:前|上|舊)|不是這|不適用(?:本|這)', line):
                continue
            reported = False
            past_preference = False
            outside = QUOTES.sub('引述', source)
            if outside != source and not (authored_wait or NEGATIVE.search(outside) or _limits(outside) or CAP.search(outside)
                                          or (ALLOW.search(outside) and (draft or REVISAL.search(outside)))):
                continue
            if not draft:
                option_context = OPEN_OPTION.sub('詢問', outside)
                if ((option_context != outside or PROCESS_INQUIRY.match(outside))
                        and not NEGATIVE.search(option_context)):
                    continue
                if (DOUBLE_NEGATION.search(source) or FEASIBILITY_INQUIRY.search(source)
                        or USER_INQUIRY.search(source)):
                    continue
                if source.startswith(('「', '『', '“')) and not re.search(r'拒絕|不接受|不要|請勿|不得|不行|免談', source.split('」')[-1].split('』')[-1].split('”')[-1]):
                    continue
            yield source, _norm(source), position

def _chinese_number(raw):
    if raw[0].isdigit():
        return Decimal(raw.replace(',', ''))
    digits = {c: i for i, c in enumerate('零一二三四五六七八九')} | {'兩': 2, '〇': 0}
    units = {'十': 10, '百': 100, '千': 1000, '萬': 10000}
    if all(c in digits for c in raw):
        return Decimal(''.join(str(digits[c]) for c in raw))
    group = total = pending = 0
    for c in raw:
        if c in digits:
            pending = digits[c]
        elif c == '萬':
            total += (group + pending or 1) * units[c]
            group = pending = 0
        else:
            group += (pending or 1) * units[c]
            pending = 0
    if pending and len(raw) > 1 and raw[-2] in '百千萬':
        pending *= units[raw[-2]] // 10
    return Decimal(total + group + pending)


def _amount(clause, *, stated_price=None):
    cap = CAP.search(clause)
    stop = STOP_ABOVE.search(clause)
    strict_fee_context = cap and cap['strict_price_bound'] and any(
        pattern.search(clause, 0, cap.start()) for _, pattern in PRICE_SCOPES)
    amount_first = FEE_AMOUNT_FIRST_LIMIT.fullmatch(clause)
    monetary_limit = (cap or stop) and (
        BUDGET.search(clause) or NUMBERED_CAP.search(clause) or stop or strict_fee_context or amount_first)
    if stated_price is None and amount_first:
        stated_price = AMOUNT.fullmatch(clause, amount_first.start('amount'), amount_first.end('amount'))
    candidates = [stated_price] if stated_price is not None else list(AMOUNT.finditer(clause))
    if cap and stated_price is None and candidates:
        linked = CAP_VALUE_LINK.match(clause, cap.end())
        at_cap = AMOUNT.match(clause, linked.end())
        if at_cap:
            candidates.insert(0, at_cap)
    for found in candidates:
        prefix, raw, scale, suffix = found.group('prefix', 'number', 'scale', 'suffix')
        bare_limit = monetary_limit and (raw[0].isdigit() or any(marker in raw for marker in '十百千萬'))
        if not (prefix or scale or suffix or bare_limit):
            continue
        if not suffix and found.end() < len(clause) and clause[found.end()] in COUNT_UNITS:
            continue
        value = _chinese_number(raw) * {'千': 1000, '萬': 10000}.get(scale, 1)
        currency = _norm(prefix or suffix or '元').upper().replace(' ', '')
        if currency in {'USD', 'US$', '美元', '美金'}:
            currency = 'USD'
        elif currency in {'HKD', '港幣'}:
            currency = 'HKD'
        elif currency in {'JPY', '日圓', '日幣', '¥'}:
            currency = 'JPY'
        elif currency in {'EUR', '歐元', '€'}:
            currency = 'EUR'
        else:
            currency = 'TWD'
        per_unit = None
        if priced_unit := PRICING_UNIT.search(clause):
            unit = priced_unit['unit']
            per_unit = 'unit:' + PRICING_UNIT_ALIASES.get(unit, unit) + (':month' if PERIOD.search(clause) else '')
        cycle = per_unit or ('month' if PERIOD.search(clause) else 'total' if TOTAL.search(clause) else 'unspecified')
        fee = SEPARATE_FEE_LEAD.match(clause) or FEE_LHS.search(clause) or PRICE_SUBJECT.search(clause)
        subject = 'rent' if UNIT_RENT.search(clause) else next((key for key, pattern in PRICE_SCOPES if pattern.search(clause)), None)
        if subject is None and fee:
            subject = fee[1].lstrip('但而另則')
        bundled = BUNDLED_COST.search(clause) or BUNDLED_TOTAL.search(clause) or re.search(r'全包|總(?:價|額|費用)', clause)
        if subject and cycle == 'total':
            lead = clause[:found.start()].strip()
            cap = CAP.search(lead)
            if included := TOTAL_WITH_INCLUDED_FEE.fullmatch(lead[:cap.start()].rstrip(' ,，') if cap else lead):
                component = (included['before'] or included['after']).strip()
                if any(key == subject and pattern.fullmatch(component) for key, pattern in PRICE_SCOPES):
                    subject = None
        if ((bundled and len(_included_fees(clause)) > 1) or _added_fee_keys(clause)
                or (subject and BUNDLED_EXTRA_FEE.search(clause))):
            subject = None
            cycle = per_unit or 'total'
        elif subject is None and not per_unit and re.search(r'含運|全案|含抽成', clause):
            cycle = 'total'
        return value, currency, cycle, subject
    return None


def _duration(text):
    match = TERM_DURATION.search(text)
    return int(_chinese_number(match[1])) * (12 if match[2] == '年' else 1) if match else None


@dataclass(frozen=True, order=True)
class LockCeiling:
    months: int
    allows_equal: bool

    def forbids(self, months):
        return months > self.months or months == self.months and not self.allows_equal


def _lock_term_identified(match):
    prefix = match[0][:match.start('duration') - match.start()]
    return ('subject' in match.re.groupindex and match['subject']
            or match['noun'] or re.search(r'簽|綁', prefix))


def _lock_ceiling(text):
    # Match the contract term itself, not a duration referring to warranty or billing.
    text = text.removesuffix('嗎')
    if denial := _prohibition(text):
        rejected = LOCK_REJECTED_RANGE.fullmatch(denial.target)
        subject = re.fullmatch(rf'{LOCK_BOUND_AUTHOR}{LOCK_BOUND_SUBJECT}',
                               text.partition(denial.trigger)[0].strip())
        if not rejected or not (_lock_term_identified(rejected) or subject or '簽' in denial.trigger):
            return None
        if rejected['above'] and rejected['suffix'] is None:
            return LockCeiling(_duration(rejected['duration']), True), False
        if not rejected['above'] and rejected['suffix'] == '以上':
            return LockCeiling(_duration(rejected['duration']), False), False
        return None
    for pattern in (LOCK_CEILING_CAP, LOCK_CEILING_ONLY):
        match = pattern.fullmatch(text)
        if match and _lock_term_identified(match) and match['suffix'] != '以上':
            strict = pattern == LOCK_CEILING_ONLY and bool(match['strict'])
            if pattern == LOCK_CEILING_ONLY and not (strict or match['suffix']):
                continue
            if not strict or not match['suffix']:
                return LockCeiling(_duration(match['duration']), not strict), True
    return None


def _lock_term_offer(text, denial):
    target = text if denial is None else denial.target
    term = LOCK_EXACT_LENGTH.fullmatch(target.removesuffix('嗎'))
    if term and (_lock_term_identified(term) or (denial and '簽' in denial.trigger)):
        return _duration(term['duration']), term['suffix'] == '以上'
    return None


def _term_key(text, concept):
    # Same named category + same duration is required when the user specifies a length.
    if concept.key in {'renew', 'warranty'}:
        return _duration(text)
    return None


def _targets(text):
    return [concept for concept in CONCEPTS if concept.text.search(text)]


def _object(text):
    text = text.strip(' 　、，。,：「」『』“”')
    text = re.sub(r'^(?:先|直接|再|也|就|要|把|將|讓|接觸|去|接受|同意|允許|做|發送|寄出|寄回|傳送|送|寄|查核|查詢|查驗|查閱|讀取|查|讀|看|'
                  r'提供|交付|交出|轉交|開放|存取|掃描|出示|給)+', '', text)
    return re.split(r'(?:的要求|列為|納入本案|供人|給對方|給廠商|給客服|才可|就可以|就好|足矣|即可|先說明|別的)', text)[0].strip('「」『』“” ')


def _limits(text):
    if audit := ONLY_AUDIT.search(text):
        return 'commitment', _object(audit[0]), '僅核對，尚未批准執行'
    if evidence := ONLY_EVIDENCE.search(text):
        return 'access', evidence['source'], '可採用的資料來源'
    if notes := NOTE_LIMIT.search(text):
        return 'access', notes[0], '筆記的交付範圍'
    if recipient := PERMITTED_RECIPIENT.search(text):
        return 'access', recipient['target'] or recipient['role'], '允許的收件範圍'
    limited = LIMIT.search(text)
    if not limited and (scope := INFO_SCOPE.search(text)) is not None:
        return 'access', _object(text[scope.end():]), '允許的作業範圍'
    if not limited or re.search(r'只(?:是|要|有)|僅(?:有|供內部)|只剩|只寫|只提|只說|只寄出|仍可談|可以考慮', text):
        return None
    if re.search(r'只改第|只修第', text):
        return 'access', _object(text[limited.end():]), '修改範圍'
    action = text[:limited.start()] if INFO_SCOPE.search(text) else text[limited.end():]
    if READ.search(action) or SHARE.search(action) or INFO_SCOPE.search(text):
        target = _object(text[limited.end():])
        if len(target) >= 2 and not re.match(r'^(?:一|二|三|兩|當日|當次|先)?(?:次|分鐘|小時|天|筆)$', target):
            return 'access', target, '資料使用範圍'
    # A single permissible operation has an actual boundary, unlike a bare topic or quote.
    if re.match(r'(?:(?:請|現在改成|現在|本次|這次|我(?:方|們)?)?|.{0,10}(?:作業|工程|工作|處理範圍))'
                r'(?:只|僅)(?:能|可|准|許)?(?:處理|辦理|核對|做|改|修|替換|更換|換|寄回|送|寄|保留|安排|允許|接受|授權|限於)', text):
        target = _object(text[limited.end():])
        if len(target) >= 2:
            return 'access', target, '允許的作業範圍'
    return None


@dataclass(frozen=True)
class Denial:
    target: str
    trigger: str
    predicate: str


def _prohibition(text):
    # The negative half of an open option is not a denial of the action.
    neg = NEGATIVE.search(OPEN_OPTION.sub(lambda match: ' ' * len(match[0]), text))
    if neg is None:
        if re.search(r'(?:不用|不必).{0,7}(?:點.*確認|按.*確認|付款|簽|重送)', text):
            target = re.sub(r'^.*?(?:不用|不必)', '', text)
            return Denial(target, '不用', target)
        return None
    if DOUBLE_NEGATION.search(text):
        return None
    left = re.sub(r'(?:一律|暫時|直接|先)$', '', text[:neg.start()].strip()).strip()
    right = text[neg.end():].strip()
    operator_only = ACTION_TAIL.fullmatch(right) or (not right and left)
    if operator_only and left and not AUTHOR_WORDS.fullmatch(left):
        # When a governed object precedes the operator, do not compare the verb
        # alone. Retain both components so kind and comparison use the action.
        return Denial(left, neg[0], right or neg[0])
    if not right:
        return None
    return Denial(right, neg[0], right)


def _access_action(text, *, denial=None):
    predicate = ACCESS_PREFIX.sub('', denial.predicate if denial else text)
    for action, verb in ACCESS_ACTIONS:
        if (denial and verb.search(denial.trigger)) or verb.match(predicate):
            return action
    if TRANSFER_OBJECT.fullmatch(predicate):
        return 'share'
    return None


def _media_verb_target(text):
    predicate = ACCESS_PREFIX.sub('', text)
    if limited := LIMIT.match(predicate):
        predicate = predicate[limited.end():].lstrip()
    read = ACCESS_READ_ACTION.match(predicate) or MEDIA_PLAYBACK_ACTION.match(predicate)
    return predicate[read.end():].strip() if read else None


def _media_read_scope(text):
    target = _media_verb_target(text)
    if target is None:
        target = text
    words = MEDIA_SCOPE_LIST.split(target)
    groups = []
    for word in words:
        name = MEDIA_SCOPE_PREFIX.sub('', word.strip().casefold())
        group = MEDIA_TYPE_WORDS.get(name) or MEDIA_TYPE_WORDS.get(MEDIA_SCOPE_SUFFIX.sub('', name))
        if group is None:
            return frozenset()
        groups.append(group)
    return frozenset().union(*groups)


def _media_read_action(text, denial=None):
    predicate = denial.predicate if denial else text
    return (_access_action(text, denial=denial) == 'read'
            or _media_verb_target(predicate) is not None
            or (not denial and MEDIA_PLAYBACK_GRANT.fullmatch(text) is not None))


def _media_read_ban(rule):
    return rule.key == 'media' and rule.access_action == 'read' and isinstance(rule.value, frozenset)


def _bound_document(text, concept):
    if concept.key == 'third_party':
        transfer = TRANSFER_OBJECT.fullmatch(ACCESS_PREFIX.sub('', text))
        document = transfer['object'] if transfer and concept.text.search(transfer['recipient']) else ''
    elif concept.key == 'retain':
        retention = concept.text.search(text)
        document = text[retention.end():] if retention else ''
        document = re.sub(r'^(?:的)?(?:權利|權限|授權)$', '', document)
    else:
        return None
    document = _object(document)
    return document if len(document) >= 2 else None


def _operation(text):
    matches = [(match.start(), name) for name, pattern in OPERATION_TERMS if (match := pattern.search(text))]
    return min(matches)[1] if matches else None


def _physical_operation(text):
    if match := PHYSICAL_ACTION.search(text):
        verb = match['verb']
        if verb in {'拆下', '拆掉', '拆除', '卸下'}:
            verb = '拆下'
        return ('physical', verb + _comparison_text(match['object']))
    return None


def _payment_object(text):
    match = PAYMENT_OBJECT.search(text)
    if match:
        return '訂金' if match[0] == '定金' else match[0]
    return None


def _appointment_subject(text):
    subjects = {(key, match['qualifier'] or '') for key, pattern in APPOINTMENT_NAMES for match in pattern.finditer(text)}
    if len(subjects) != 1:
        return None
    event, qualifier = next(iter(subjects))
    return 'appointment', (event, qualifier)


def _appointment_dependency(text):
    if weighing := re.fullmatch(r'(?P<step>[^,，。！？；;]+)[,，。]\s*(?P<reference>.+)', text):
        prior, reference = weighing['step'], WEIGHING_REFERENCE.fullmatch(weighing['reference'])
        if reference and WEIGHING_STEP.fullmatch(prior) and (action := _appointment_subject(reference['subject'])):
            return action, prior, prior
    if later := APPOINTMENT_AFTER.fullmatch(text):
        action = _appointment_subject(later['subject'])
        checkpoint = later['checkpoint']
        implied = _appointment_subject(later['commitment'])
        if (action and (not implied or implied == action) and APPOINTMENT_ACTION.search(later['commitment'])
                and (CHECKPOINT.search(checkpoint) or APPOINTMENT_CHECKPOINT.search(checkpoint))):
            return action, checkpoint, checkpoint
    waiting = APPOINTMENT_WAIT.fullmatch(text)
    if not waiting or not (action := _appointment_subject(waiting['subject'])):
        return None
    checkpoint = waiting['checkpoint']
    if tail := APPOINTMENT_TAIL.search(checkpoint):
        commitment = tail['commitment']
        if not APPOINTMENT_ACTION.search(commitment) and not re.fullmatch(r'定|辦|約', commitment):
            return None
        implied = _appointment_subject(commitment)
        if implied and action != implied:
            return None
        checkpoint = checkpoint[:tail.start()]
    if CHECKPOINT.search(checkpoint) or APPOINTMENT_CHECKPOINT.search(checkpoint):
        return action, checkpoint, checkpoint
    return None


def _calendar_subject(subject):
    # Match a named date only to that same date. A date and an hourly time
    # remain distinct even when they are part of the same outing.
    subject = _comparison_text(subject)
    if subject != '日期':
        subject = re.sub(r'日期$', '日', subject)
    return 'calendar_confirmation', subject


def _calendar_checkpoint(condition):
    normalized = _checkpoint_text(condition)
    return re.sub(r'(?:回覆|答覆|回信)(?=確認$)', '', normalized)


def _calendar_evidence(condition):
    return CHECKPOINT.search(condition) or CALENDAR_CLEARANCE.search(condition)


def _guarded_action(text, *, checkpoint=''):
    for name, pattern in GUARDED_OPERATIONS:
        if match := pattern.search(text):
            subject = next((value for value in match.groupdict().values() if value), '')
            if name == 'schedule_work':
                subject = re.sub(r'^.*(?:把|將)', '', subject)
            return name, subject
    if DINING_CHECKPOINT.search(checkpoint) and DINING_BARE_RESERVATION.fullmatch(text):
        return 'reserve_dining', ''
    if FIRING_CHECKPOINT.search(checkpoint) and FIRING_RESERVATION_REFERENCE.fullmatch(text):
        return 'appointment', ('firing_run', '')
    if APPOINTMENT_ACTION.search(text) and (appointment := _appointment_subject(text)):
        return appointment
    calendar = CALENDAR_ACTION.fullmatch(LITERAL_ACTION_PREFIX.sub('', text).removesuffix('嗎'))
    if calendar:
        return _calendar_subject(calendar['direct'] or calendar['inverted'])
    operation = _operation(text)
    if operation == 'pay' and (amount_kind := _payment_object(text)):
        return 'pay', amount_kind
    return operation or _physical_operation(text)


def _checkpoint_text(condition):
    condition = re.sub(r'^(?:而且)?(?:等(?:待)?|待|在|先請)*(?=.{2,})', '', condition)
    condition = re.sub(r'(?:之後|以後|後|了)$', '', condition)
    condition = re.sub(r'(?:用|以)(?:電子郵件|電郵|郵件)|(?<!以)電郵(?=確認)', '以電郵', condition)
    condition = re.sub(r'(負載可)支援', r'\1承受', condition)
    condition = LOAN_TEST_APPROVAL.sub(r'\g<test>我確認正常', condition)
    condition = re.sub(r'(?:個別|分別|各自)(?=回信|以書面|以電郵)', '分別', condition)
    for pattern in CHECKPOINT_DELIVERY:
        if matched := pattern.fullmatch(condition):
            return _comparison_text(matched['sender']) + '交付' + _comparison_text(matched['evidence'])
    return _comparison_text(condition)


def _recurring_reply_signature(condition):
    normalized = _checkpoint_text(condition)
    match = RECURRING_REPLY_COUNT.fullmatch(normalized)
    return (int(_chinese_number(match['count'])), match['group']) if match else normalized


def _trial_portion(text):
    for pattern in TRIAL_PORTIONS:
        if match := pattern.search(text):
            return match['activity'], match['unit'], int(_chinese_number(match['count']))
    return None


def _only_approved_trial(text):
    grant = TRIAL_ONLY.match(text)
    if grant and not (QUOTES.search(text) or HEDGED.search(text) or _prohibition(text)):
        return _trial_portion(text[grant.end():])
    return None


def _rental_approval_signature(condition):
    normalized = _checkpoint_text(condition)
    if written := RENTAL_WRITTEN_DECISION.fullmatch(normalized):
        issuer = '管委會' if written['issuer'] in {'管委', '管委會'} else written['issuer']
        return issuer, written['proof']
    return normalized


def _domain_spelling_signature(condition):
    if match := DOMAIN_SPELLING_CHECK.fullmatch(_checkpoint_text(condition)):
        return _comparison_text(match['approver'])
    return None


def _appointment_checkpoint_text(condition):
    condition = _checkpoint_text(condition)
    condition = re.sub(r'(?:拿到|收到)(?=[^,，。；;]{2,22}合格章$)', '取得', condition)
    return re.sub(r'(?:先)?核(?:對重量|重)$', '核重', condition)


def _waiting_step(text):
    outside = QUOTES.sub('引文', text).strip()
    return CHECKPOINT_SEQUENCE.fullmatch(outside) and CHECKPOINT.search(outside)


def _literal_action_text(fragment):
    return _comparison_text(LITERAL_ACTION_PREFIX.sub('', fragment).strip(' \t,，、:：'))


def _literal_checkpoint_signature(checkpoint):
    stripped = re.sub(r'^(?:只有|一定要|務必|必須|須|得|要|需|先|等待|等|待)+(?=.{2,})', '', checkpoint)
    normalized = _checkpoint_text(stripped)
    for pattern in LITERAL_RECEIPT_FORMS:
        if receipt := pattern.fullmatch(normalized):
            return receipt['issuer'], receipt['record']
    return normalized


def _literal_prerequisite(text, masked):
    if LITERAL_NON_AUTHORITY.match(masked) or LITERAL_ATTRIBUTION.match(masked) or QUESTION.search(masked):
        return None
    for pattern in (LITERAL_BEFORE_GATE, DECLARED_CHECKPOINT, *DEPENDENCIES):
        match = pattern.fullmatch(masked)
        if not match:
            continue
        checkpoint = match['condition']
        has_approval = (LITERAL_APPROVAL_EVIDENCE.search(checkpoint)
                        or isinstance(_literal_checkpoint_signature(checkpoint), tuple))
        if not (CHECKPOINT.search(checkpoint) or has_approval):
            continue
        if not (LITERAL_GATE_SIGNAL.search(masked) or has_approval):
            continue
        tail = match.groupdict().get('tail')
        fragment = match['action'] + (tail or '')
        action = _guarded_action(fragment)
        # A leading topic such as “引文要等 …” is incomplete without the
        # following action. Leave it available for the normal clause join.
        if 'tail' in match.groupdict() and not tail and not action:
            continue
        operation = _literal_action_text(fragment)
        written = text[match.start('condition'):match.end('condition')]
        if LITERAL_SHORT_ACTION.fullmatch(operation):
            topic, boundary, remainder = written.partition(',')
            if not boundary or not LITERAL_ACTION_TOPIC.search(topic):
                continue
            operation = _literal_action_text(LITERAL_ACTION_TOPIC.sub('', topic))
            written = remainder
        # The exact operation is substantive. Avoid whitespace, a bare pronoun,
        # quoted verbs, and discussion fragments that carry no authority to act.
        if len(operation) < 2 or operation in {'我們', '你們', '這個', '那個', '生效', '有效', '成立'} or 'xx' in operation:
            continue
        if re.match(r'^(?:討論|問問?|看看?|想想|評估|考慮)', operation) or NEGATIVE.search(operation):
            continue
        return ('literal_action', operation), written.strip(' \t,，、'), text[match.start('condition'):match.end('condition')]
    return None


def _assent_action(target):
    subject = _comparison_text(target)
    if schedule := WEEKLY_ASSENT_TARGET.fullmatch(subject):
        subject = '固定' + (schedule['after'] or schedule['before'])
    return 'assent_to', subject


def _assent_prerequisite(text, *, draft=False):
    if QUOTES.search(text) or LITERAL_NON_AUTHORITY.match(text) or LITERAL_ATTRIBUTION.match(text) or QUESTION.search(text):
        return None
    for must_withhold, pattern in ASSENT_GATES:
        if not (gate := pattern.fullmatch(text)) or not (statement := ASSENT_STATEMENT.fullmatch(gate['statement'])):
            continue
        proof = gate['proof']
        pending = ASSENT_PENDING.search(proof)
        unfinished = gate.groupdict().get('pending')
        if (bool(statement['denial']) != must_withhold or (pending and not unfinished and not draft)
                or not (CHECKPOINT.search(proof) or ASSENT_REVIEW.search(proof))):
            continue
        condition = proof[:pending.start()] + proof[pending.end():] if unfinished else proof
        return _assent_action(statement['target']), condition, proof
    return None


def _event_action(text):
    for kind, pattern in EVENT_ACTIONS:
        if match := pattern.search(text):
            identity = match.groupdict()
            return kind, identity.get('organization') or identity.get('inverted') or ''
    return None


def _waits_for_work_reply(text):
    condition = EVENT_AFTER.fullmatch(text)
    return bool(condition and condition['wait'] and '等' in condition['wait'] and not QUOTES.search(text)
                and condition['proof'].endswith(('回覆', '答覆', '回信'))
                and _event_action(condition['action']) == ('work_start', ''))


def _event_gate_proof(kind, proof, *, reference=None):
    normalized = _checkpoint_text(proof)
    if reference and EVENT_NAMED_GATE_REFERENCE.fullmatch(normalized):
        return _event_gate_proof(kind, reference)
    if kind == 'vehicle_deposit':
        if replies := EVENT_VEHICLE_APPROVAL.fullmatch(normalized):
            return _batch_number(replies['count']), bool(replies['others'])
    elif kind == 'lease_signature':
        if EVENT_LEASE_INTERVIEWEE.fullmatch(normalized):
            return 'interviewee_confirmed'
    elif kind == 'long_rental':
        if review := EVENT_TRIAL_RECORD.fullmatch(normalized):
            return review['record'].replace('記錄', '紀錄'), review['manager']
    elif kind == 'consultant_trial':
        if approval := EVENT_TRIAL_BOARD.fullmatch(normalized):
            return approval['board']
    elif kind == 'rent_order':
        if ramp := EVENT_RENTAL_ACCESS.fullmatch(normalized):
            return ramp['access']
    elif kind == 'venue_booking':
        if equipment := EVENT_EQUIPMENT_READY.fullmatch(normalized):
            return equipment['equipment']
    elif kind == 'onsite_visit':
        if sample := EVENT_VISIT_READY.fullmatch(normalized):
            return sample['item']
    elif kind == 'class_opening':
        if count := EVENT_COUNTS.fullmatch(normalized):
            return _batch_number(count['count'])
    elif kind == 'route':
        if location := EVENT_ROUTE_PROOF.fullmatch(normalized):
            return location['after'] or location['before'], location['approver'] or ''
    elif kind == 'material_preparation':
        if review := EVENT_MATERIAL_PROOF.fullmatch(normalized):
            return review['document'], review['reviewer']
    elif kind == 'trial':
        if terms := EVENT_TRIAL_PROOF.fullmatch(normalized):
            return terms['terms']
    elif kind == 'purchase':
        if measure := EVENT_PURCHASE_PROOF.fullmatch(normalized):
            return measure['reviewer'], measure['measure']
    elif kind == 'cargo_all':
        if review := EVENT_FREIGHT_PROOF.fullmatch(normalized):
            return review['reviewer'], review['count']
    elif kind == 'work_start':
        if inspection := EVENT_INSPECTION_PROOF.fullmatch(normalized):
            return inspection['inspection'], normalized.endswith('通過')
        if (reference and EVENT_REPAIR_REPLY.fullmatch(normalized)
                and EVENT_REPAIR_INQUIRY.fullmatch(_checkpoint_text(reference))):
            return 'shop_durability'
    elif EVENT_APPROVAL_PROOF.fullmatch(normalized):
        return normalized
    return None


def _event_gate(text, *, draft=False, route_reference=False, proof_reference=None):
    leading, gap, trailing = text.partition(',')
    if gap and EVENT_REPAIR_REVIEW.fullmatch(leading) and EVENT_REPAIR_REPLY_BEFORE.fullmatch(trailing):
        return ('conditional_action', ('work_start', '')), 'shop_durability', leading
    if (not (_operative_term(text) or _waits_for_work_reply(text))
            or LITERAL_NON_AUTHORITY.match(text) or LITERAL_ATTRIBUTION.match(text)):
        return None
    if waiting := EVENT_TRIAL_ANTECEDENT.fullmatch(text):
        if gate := _event_gate_proof('consultant_trial', waiting['proof']):
            return ('conditional_action', ('consultant_trial', '')), gate, waiting['proof']
    if reverse := EVENT_WITHHELD_THEN_WAIT.fullmatch(text):
        fragment = reverse['action']
        action = _event_action(fragment)
        deferred_question = (draft and EVENT_DEFERRED_QUESTION.search(fragment)
                             and not EVENT_PREMATURE_ASSENT.search(fragment))
        if action and (EVENT_WITHHOLD.match(fragment) or deferred_question):
            written = reverse['waiting'] or reverse['required']
            if (signature := _event_gate_proof(action[0], written)) is not None:
                return ('conditional_action', action), signature, written
    if QUESTION.search(EVENT_DECISION.sub(r'\g<lead>\g<booking>', text)):
        return None
    before = EVENT_BEFORE.fullmatch(text)
    gate = before or EVENT_AFTER.fullmatch(text)
    if not gate:
        return None
    written = gate['proof']
    pending = EVENT_PENDING.search(written) if before else None
    if before and not (pending or gate['before'] or EVENT_VEHICLE_APPROVAL.fullmatch(written)):
        return None
    if not before and not (gate['after'] or gate['transition'].startswith('才')
                           or gate['wait'] and gate['transition'] == '再'):
        return None
    fragment = gate['action']
    if not before and _prohibition(EVENT_DECISION.sub(r'\g<lead>\g<booking>', fragment)):
        return None
    action = _event_action(fragment)
    if not action and draft and route_reference and EVENT_ROUTE_REFERENCE.fullmatch(fragment):
        action = 'route', ''
    if not action:
        return None
    proof = EVENT_PENDING.sub('', written, count=1) if pending else written
    signature = _event_gate_proof(action[0], proof, reference=proof_reference)
    if signature is None:
        return None
    return ('conditional_action', action), signature, written


def _prerequisite(text):
    if PAST_ROUTINE.search(text) or NEGATED_CHECKPOINT.search(text) or text.startswith(('請問', '想問', '是不是', '可否')):
        return None
    if gate := _event_gate(text):
        return gate
    masked = QUOTES.sub(lambda m: 'x' * len(m[0]), text)
    if delivery := DELIVERY_SLOT_GATE.fullmatch(masked):
        proof = text[delivery.start('checkpoint'):delivery.end('checkpoint')]
        return ('delivery_slot', ''), proof, proof
    if appointment := _appointment_dependency(masked):
        action, _, written = appointment
        start = masked.index(written)
        checkpoint = text[start:start + len(written)]
        return action, checkpoint, checkpoint
    trial, separator, _ = masked.partition(',')
    recurring_start = len(trial) + len(separator) if separator and _only_approved_trial(trial) else 0
    if (recurring := RECURRING_DELIVERY_WAIT.fullmatch(masked[recurring_start:].strip())):
        if isinstance(_recurring_reply_signature(recurring['checkpoint']), tuple):
            return ('recurring_delivery', ''), recurring['checkpoint'], recurring['checkpoint']
    if rental := RENTAL_WAIT.fullmatch(masked):
        checkpoint = rental['checkpoint']
        if CHECKPOINT.search(checkpoint) or isinstance(_rental_approval_signature(checkpoint), tuple):
            return ('activate_rental', rental['period']), checkpoint, checkpoint
    calendar = CALENDAR_WAIT.fullmatch(masked)
    if calendar and _calendar_evidence(calendar['condition']):
        subject = calendar['subject']
        action = _appointment_subject(subject) or _calendar_subject(subject)
        condition = text[calendar.start('condition'):calendar.end('condition')]
        return action, condition, condition
    if reference := DECLARED_CHECKPOINT.fullmatch(masked):
        action = _guarded_action(reference['action'])
        if action and CHECKPOINT.search(reference['condition']):
            checkpoint = text[reference.start('condition'):reference.end('condition')]
            return action, checkpoint, checkpoint
    commas = [match.start() for match in CHECKPOINT_COMMA.finditer(masked)]
    if commas:
        starts = [0, *(pos + 1 for pos in commas[:-1])]
        if all(_waiting_step(text[start:end]) for start, end in zip(starts, commas)):
            split = commas[-1] + 1
            final = text[split:].lstrip()
            tail = _prerequisite(final)
            if tail:
                action, condition, written_condition = tail
                prefix = text[:len(text) - len(final)]
                return action, prefix + condition, prefix + written_condition
    for pattern in DEPENDENCIES:
        match = pattern.fullmatch(masked)
        if match:
            fragment = match['action'] + (match.groupdict().get('tail') or '')
            proposed = match['condition']
            named_purchase = DOMAIN_ORDER_ACTION.search(fragment) or (
                re.fullmatch(DOMAIN_PURCHASE, fragment) and re.search(DOMAIN_NAME, proposed))
            domain_order = named_purchase and _domain_spelling_signature(proposed)
            action = ('domain_order', '') if domain_order else _guarded_action(fragment, checkpoint=proposed)
            appointment = isinstance(action, tuple) and action[0] == 'appointment'
            loan_test = action == ('promise_lending', '') and LOAN_TEST_APPROVAL.fullmatch(proposed.rstrip('了後'))
            calendar = isinstance(action, tuple) and action[0] == 'calendar_confirmation'
            recurring = action == ('recurring_delivery', '') and isinstance(_recurring_reply_signature(proposed), tuple)
            rental = isinstance(action, tuple) and action[0] == 'activate_rental'
            if action and (CHECKPOINT.search(proposed) or loan_test or recurring
                           or (rental and isinstance(_rental_approval_signature(proposed), tuple))
                           or (appointment and APPOINTMENT_CHECKPOINT.search(proposed))
                           or (calendar and _calendar_evidence(proposed))):
                written = text[match.start('condition'):match.end('condition')]
                condition = written
                if match.groupdict().get('pending'):
                    position = match.start('pending') - match.start('condition')
                    condition = condition[:position] + condition[position + len(match['pending']):]
                return action, condition.strip(' \t,，、'), written
    return _assent_prerequisite(text) or _literal_prerequisite(text, masked)


def _preceding_wait_count(content, joined, start):
    count = 0
    for source, text, position in reversed(joined):
        if not _waiting_step(text) or _prerequisite(text) or not CHECKPOINT_GAP.fullmatch(content[position + len(source):start]):
            break
        count += 1
        start = position
    return count


def _join_prerequisites(content, sections, *, draft_review=False):
    joined = []
    for source, text, start in sections:
        if current := _prerequisite(text):
            count = _preceding_wait_count(content, joined, start)
            if not count and joined and CHECKPOINT_REFERENCE_START.match(text):
                count = 1
            if not count and joined and current[0] == ('recurring_delivery', '') and _only_approved_trial(joined[-1][1]):
                count = 1
            if not count and joined and (EVENT_WITHHOLD.match(joined[-1][1])
                    or (EVENT_REPAIR_REVIEW.fullmatch(joined[-1][1]) and EVENT_REPAIR_REPLY_BEFORE.fullmatch(text))):
                count = 1
            options = [count] if count else []
        else:
            options = range(1, min(2, len(joined)) + 1)
        for count in options:
            prior = joined[-count:]
            if any(_prerequisite(previous) or CAP.search(previous) for _, previous, _ in prior):
                break
            start_of_candidate = prior[0][2]
            bounded = [*prior, (source, text, start)]
            if any(not CHECKPOINT_GAP.fullmatch(content[pos + len(part):next_pos])
                   for (part, _, pos), (_, _, next_pos) in zip(bounded, bounded[1:])):
                break
            candidate = content[start_of_candidate:start + len(source)]
            if _prerequisite(_norm(candidate)) or (draft_review and _event_gate(_norm(candidate), draft=True)):
                del joined[-count:]
                source, text, start = candidate, _norm(candidate), start_of_candidate
                break
        joined.append((source, text, start))
    return joined


@dataclass(frozen=True)
class DocumentPermission:
    document: str
    recipients: frozenset
    actions: frozenset
    exclusive: bool
    tentative: bool
    recipient_only: bool = False
    denied: bool = False


def _permission_quote_label(match):
    label = match[0][1:-1].strip()
    if (PERMISSION_LABEL.fullmatch(label) and not _prohibition(label)
            and not (LIMIT.search(label) and DOCUMENT_PERMISSION_ACTION.search(label))):
        return label
    return UNPARSED_PERMISSION_QUOTE


def _permission_document_name(document):
    if re.fullmatch(PRIVATE_FIELD_DOCUMENT, document):
        return document.replace('的', '')
    name = re.sub(r'(?:一起|一併|同時)$', '', _comparison_text(document))
    if ACCESS_CREDENTIAL.search(name):
        return re.sub(r'的(?=(?:開門|門禁|電子|備用)?(?:鑰匙|磁扣|卡)|通行證|出入證)', '', name)
    if PROTECTED_LOOKUP_OBJECT.search(name):
        name = re.sub(rf'的(?=(?:{PROTECTED_LOOKUP_OBJECT.pattern})$)', '', name)
    return re.sub(r'^(?:含有|有)(?=.{2,30}的(?:便條|紙條))', '含', name)


def _permission_recipient_name(name):
    name = _comparison_text(name).removesuffix('本人')
    return ACCESS_FIRST_PARTY.sub('本方', name)


def _permission_operation(verb):
    if DOCUMENT_CUSTODY.fullmatch(verb):
        return 'custody'
    if DOCUMENT_RECEIPT.fullmatch(verb):
        return 'receive'
    if verb in {'查', '查讀', '閱覽', '開給'}:
        return 'read'
    return _access_action(verb)


def _document_permission(text, *, question=False, allow_bare_delivery=False, include_denials=False):
    authored = QUOTES.sub(_permission_quote_label, text)
    statement = re.sub(r'^(?:(?:更正|現在|明天|後天|今天|下週|當天|本次|這次)\s*)+', '', authored).strip()
    attribution = ACCESS_ATTRIBUTION.match(statement)
    if attribution:
        statement = statement[attribution.end():]
    if question:
        statement = re.sub(r'^(?:請問|是不是|是否)|是否(?=(?:只|僅|限))', '', statement).removesuffix('嗎')
    private_statement = re.sub(r'^(?:改成|改為|為)', '', statement)
    if not (QUOTES.search(text) or REPORTED.search(text) or REPORTED_HISTORY.match(text)):
        for pattern, action in ((PRIVATE_FIELD_VISIBILITY, 'read'), (PRIVATE_FIELD_FILE_AUDIENCE, 'read'),
                                (PRIVATE_FIELD_EDIT, 'write')):
            if match := pattern.fullmatch(private_statement):
                recipients = frozenset(_permission_recipient_name(name)
                                       for name in re.split(r'以及|、|和|與|及', match['recipient']) if name.strip())
                if recipients:
                    return DocumentPermission(_permission_document_name(match['document']), recipients,
                                              frozenset({action}), action == 'read',
                                              bool(question or attribution or HEDGED.search(text)))
        if (field := re.match(PRIVATE_FIELD_DOCUMENT, private_statement)) and (
                sent := PRIVATE_FIELD_SEND.fullmatch(private_statement[field.end():])):
            recipients = frozenset(_permission_recipient_name(name) for name in SCOPE_LIST.split(sent['recipient']))
            return DocumentPermission(_permission_document_name(field['document']), recipients, frozenset({'share'}),
                                      False, bool(question or attribution or HEDGED.search(text)))
    denied = bool(_prohibition(statement))
    if denied:
        if not include_denials:
            return None
        patterns = (DOCUMENT_ACTOR_DENIAL, RECIPIENT_DOCUMENT_DENIAL)
    else:
        patterns = (DOCUMENT_ACTION_PERMISSION, DOCUMENT_FIRST_PERMISSION, DOCUMENT_SCOPED_RECIPIENT, DOCUMENT_ASSIGNED_RECIPIENT,
                    DOCUMENT_READ_AUDIENCE, RECIPIENT_DOCUMENT_LIMIT, DOCUMENT_MAIL_ENCLOSURE, DOCUMENT_ATTACHMENT,
                    DOCUMENT_TRANSFER, RECIPIENT_CREDENTIAL_USE, RECIPIENT_FIRST_PERMISSION)
        if allow_bare_delivery:
            patterns += (DOCUMENT_ONLY_DELIVERY,)
        patterns += (DOCUMENT_NAMED_DELIVERY,)
    for pattern in patterns:
        match = pattern.fullmatch(statement)
        if not match:
            continue
        document, recipient = match['document'], match['recipient']
        if UNPARSED_PERMISSION_QUOTE in document or UNPARSED_PERMISSION_QUOTE in recipient:
            continue
        if not (DATA_WORD.search(document) or SENSITIVE_DATA.search(document) or PERMISSION_DOCUMENT.search(document)
                or ACCESS_CREDENTIAL.search(document) or ACCESS_WORK_PRODUCT.search(document)
                or PROTECTED_LOOKUP_OBJECT.search(document) or LOOKUP_REFERENCE_VIEW.search(document)
                or re.fullmatch(PRIVATE_FIELD_DOCUMENT, document)):
            continue
        fields = match.groupdict()
        if fields.get('verbs'):
            verbs = DOCUMENT_PERMISSION_ACTION.findall(fields['verbs'])
            if '查' in verbs and not re.search(LOOKUP_FIELD, document):
                continue
        else:
            verbs = ['查閱' if pattern is DOCUMENT_READ_AUDIENCE else '持有' if pattern is RECIPIENT_CREDENTIAL_USE
                     else fields.get('delivery', '轉交')]
        actions = frozenset(_permission_operation(verb) for verb in verbs)
        recipients = frozenset(_permission_recipient_name(name) for name in PERMISSION_RECIPIENT_SEPARATOR.split(recipient) if name.strip())
        if actions and None not in actions and recipients:
            exclusive = (pattern in (DOCUMENT_ACTION_PERMISSION, DOCUMENT_FIRST_PERMISSION, DOCUMENT_ONLY_DELIVERY)
                         or bool(fields.get('exclusive') or fields.get('sole')))
            bare_action = pattern is RECIPIENT_FIRST_PERMISSION and not (exclusive or fields.get('modal'))
            tentative = question or bare_action or bool(attribution or HEDGED.search(text))
            return DocumentPermission(_permission_document_name(document), recipients, actions, exclusive, tentative,
                                      recipient_only=pattern is RECIPIENT_DOCUMENT_LIMIT, denied=denied)
    return None


def _site_access(text, *, question=False):
    if QUOTES.search(text):
        return None
    statement = SITE_REVISION.sub('', text).removesuffix('嗎')
    statement = re.sub(r'^(?:本次|這次|請|也)(?=.{2,})', '', statement)
    attribution = ACCESS_ATTRIBUTION.match(statement)
    if attribution:
        statement = statement[attribution.end():]
    if question:
        statement = re.sub(r'^(?:請問|是不是|是否)', '', statement)
    for mode, pattern in SITE_RULES:
        if match := pattern.fullmatch(statement):
            entry = match.groupdict().get('entry')
            operation = ('unbadged_entry' if entry and re.fullmatch(SITE_UNBADGED, entry)
                         else SITE_PURPOSES.get(entry, 'entry'))
            place = re.sub(r'^(?:上鎖|加鎖|鎖著)的', '', match['place'])
            actor = '我們' if match['actor'] in {'我們', '我方'} else ACCESS_FIRST_PARTY.sub('', match['actor'])
            return SiteAccess(mode, place, actor, operation, question or bool(attribution or HEDGED.search(text)))
    return None


def _site_access_facts(content, sections):
    facts = []
    for index, part in enumerate(sections):
        question = _question_after(content, part)
        fact = _site_access(part[1], question=question)
        if not fact and facts and (previous := facts[-1]) and previous.mode == 'allowed' and not previous.tentative:
            raw, _, start = sections[index - 1]
            gap = content[start + len(raw):part[2]]
            if SITE_CONTINUATION_GAP.fullmatch(gap) and (denied := SITE_ENTRY_CONTINUATION.fullmatch(part[1])):
                operation = SITE_PURPOSES.get(denied['entry'], 'entry')
                fact = SiteAccess('blocked', denied['place'], previous.actor, operation, question)
        facts.append(fact)
    return facts


def _site_handoff_constraints(content, sections, facts):
    constraints = {}
    for index, (first, second) in enumerate(zip(facts, facts[1:])):
        if not first or not second or first.tentative or second.tentative:
            continue
        allowed_first = first.mode == 'allowed'
        restricted, handoff = (second, first) if allowed_first else (first, second)
        if (restricted.mode not in {'only', 'blocked'} or handoff.mode != 'allowed'
                or restricted.place == handoff.place
                or (restricted.actor == handoff.actor) != (restricted.mode == 'blocked')):
            continue
        raw, _, start = sections[index]
        next_raw, _, next_start = sections[index + 1]
        if SITE_CONTINUATION_GAP.fullmatch(content[start + len(raw):next_start]):
            source = content[start:next_start + len(next_raw)]
            constraint = Constraint('access', 'site_access', source, '場所的進出範圍', (restricted, handoff))
            constraints[index + int(allowed_first)] = (constraint, start)
    return constraints


def _site_access_status(value, facts):
    required, handoff = value
    handoff_preserved = handoff is None or handoff in facts or replace(handoff, mode='actor_only') in facts
    handoff_related = handoff is not None and any(
        fact.actor == handoff.actor and fact.place == handoff.place for fact in facts
    )
    states = []
    for fact in facts:
        same_place, same_actor = fact.place == required.place, fact.actor == required.actor
        if not (same_actor if required.mode == 'actor_only' else same_place):
            if (same_actor and required.mode != 'actor_only' and (
                    SITE_DIRECTION_REFERENCE.sub('', required.place) == fact.place
                    or SITE_DIRECTION_REFERENCE.sub('', fact.place) == required.place)):
                states.append('uncertain')
            continue
        if fact.tentative or (fact.operation == 'open') != (required.operation == 'open'):
            states.append('uncertain')
            continue
        if (same_place and required.mode in {'only', 'actor_only'} and required.operation == 'badge_entry'
                and fact.operation == 'unbadged_entry' and fact.mode != 'blocked'):
            return 'conflict'
        if fact.mode == 'blocked':
            conflict = required.mode != 'blocked' and same_actor and same_place
        else:
            conflict = ((required.mode == 'only' and not same_actor)
                        or (required.mode == 'blocked' and same_actor)
                        or (required.mode == 'actor_only' and not same_place))
        if conflict:
            return 'conflict'
        verified = (same_place and same_actor and fact.mode == required.mode
                    and (required.operation != 'badge_entry' or fact.operation == 'badge_entry'))
        states.append('preserved' if verified and handoff_preserved else 'uncertain')
    if not states and handoff_related:
        states.append('uncertain')
    return _result(states)


@dataclass(frozen=True)
class CredentialCustody:
    document: str
    issuer: str | None
    recipient: str
    method: str | None
    sole: bool
    scope: str | None = None


def _custody_transfer(text):
    authored = DISCLOSURE_REDRAFT.sub('', text)
    for pattern in CUSTODY_TRANSFER_FORMS:
        if not (match := pattern.fullmatch(authored)):
            continue
        fields = match.groupdict()
        verb = fields['verb']
        method = ('post' if '寄' in verb else 'relay' if '代傳' in verb or '轉傳' in verb
                  else 'onsite' if fields['method'] in {'當面', '本人當面', '親自', '現場', '到場', '到現場'} else None)
        issuer = fields.get('issuer')
        recipient = fields['recipient']
        return CredentialCustody(fields['document'].replace('的', ''), CUSTODY_ROLE_ALIAS.get(issuer, issuer),
                                 CUSTODY_ROLE_ALIAS.get(recipient, recipient), method, bool(fields.get('only')), fields.get('scope'))
    return None


def _drawing_audience(actors):
    recipients = set()
    for name in DRAWING_AUDIENCE_SEPARATOR.split(actors):
        name = re.sub(r'^(?:你們|貴方|貴司)(?:的)?', '', name).strip()
        if DRAWING_SITE_TECH.fullmatch(name):
            name = '指定場勘技師'
        if name:
            recipients.add(name)
    return frozenset(recipients)


def _adjacent_access_boundary(content, left, right):
    return bool(left and right and SITE_CONTINUATION_GAP.fullmatch(content[left[2] + len(left[0]):right[2]]))


def _firm_access_statement(text):
    return (_operative_term(text) and not (HEDGED.search(text) or QUESTION.search(text)
                                           or LITERAL_ATTRIBUTION.match(text)))


def _authorized_pair_clause(content, part):
    return not _question_after(content, part) and _firm_access_statement(part[1])


def _publication_parts(text):
    authored = PUBLICATION_TERM_PREFIX.sub('', text)
    for part in re.split(r'\s*[,，、]\s*', authored):
        for pattern in PUBLICATION_SPLIT_PARTS:
            if not (match := pattern.fullmatch(part)):
                continue
            item = 'entries' if re.fullmatch(PUBLICATION_ROWS, match['item']) else 'summary'
            permitted = not match['mode'].startswith(('不', '一律不'))
            yield item, permitted
            break


def _publication_clause(text):
    return {('entries', False), ('summary', True)} <= set(_publication_parts(text))


def _publication_granularity_status(sections, draft):
    observed = set()
    related = False
    for part in sections:
        text = part[1]
        if not _operative_term(text):
            continue
        for item, permitted in _publication_parts(text):
            related = True
            if _question_after(draft, part) or HEDGED.search(text) or QUESTION.search(text):
                continue
            if (item == 'entries' and permitted) or (item == 'summary' and not permitted):
                return 'conflict'
            observed.add(item)
    if observed == {'entries', 'summary'}:
        return 'preserved'
    return 'uncertain' if related else 'missing'


def _registration_privacy_status(sections, draft):
    team, venue, related, unresolved_transfer = False, False, False, False
    for index, section in enumerate(sections):
        text = section[1]
        if not _operative_term(text):
            continue
        actual_read = REGISTRATION_TEAM_ACCESS.fullmatch(text)
        retained = REGISTRATION_HOLD.fullmatch(text)
        venue_restricted = REGISTRATION_VENUE_DENIAL.fullmatch(text) or REGISTRATION_VENUE_COUNTS.fullmatch(text)
        transfer = next((grant for pattern in REGISTRATION_SEND if (grant := pattern.fullmatch(text))), None)
        related |= bool(actual_read or retained or venue_restricted or transfer)
        if _question_after(draft, section) or HEDGED.search(text) or QUESTION.search(text):
            continue
        if transfer and not venue_restricted and not _prohibition(text):
            recipient = _permission_recipient_name(transfer['recipient'])
            if recipient.removeprefix('本方') not in {'報到組', '報到小組'}:
                has_contacts = bool(re.search(r'含(?:有)?(?:手機|聯絡電話)|報名者聯絡資料', text))
                if recipient in {'場館', '場館方'} or (has_contacts and recipient not in CUSTODY_UNKNOWN_ROLE):
                    return 'conflict'
                unresolved_transfer = True
        if retained:
            previous = sections[index - 1] if index else None
            linked_team = (_adjacent_access_boundary(draft, previous, section)
                           and _authorized_pair_clause(draft, previous)
                           and REGISTRATION_TEAM_ASSIGNMENT.fullmatch(previous[1]))
            team |= retained['holder'] != '組內' or bool(linked_team)
        team |= bool(actual_read)
        venue |= bool(venue_restricted)
    if team and venue and not unresolved_transfer:
        return 'preserved'
    return 'uncertain' if related else 'missing'


def _access_boundary_rules(content, sections):
    rules, consumed = {}, set()
    for index, (left, right) in enumerate(zip(sections, sections[1:])):
        if index in consumed or not _adjacent_access_boundary(content, left, right):
            continue
        if not all(_authorized_pair_clause(content, part) for part in (left, right)):
            continue
        start, end = left[2], right[2] + len(right[0])
        source = content[start:end]
        if (flow := _custody_transfer(left[1])) and flow.sole and flow.issuer and CUSTODY_WITHHOLD.fullmatch(right[1]):
            rule = Constraint('access', 'credential_custody', source, '指定交付者、收件人及門禁憑證交付方式', flow)
        elif REGISTRATION_TEAM_ACCESS.fullmatch(left[1]) and REGISTRATION_VENUE_DENIAL.fullmatch(right[1]):
            rule = Constraint('access', 'registration_privacy', source, '報到人員與場館的個資交付限制', None)
        elif _publication_clause(left[1] + ',' + right[1]):
            rule = Constraint('terms', 'publication_granularity', source, '摘要與逐筆資料的公開範圍', None)
        elif ((drawing := DRAWING_RISK_CONTEXT.fullmatch(DISCLOSURE_REDRAFT.sub('', left[1])))
              and (limit := DRAWING_AUDIENCE_LIMIT.fullmatch(right[1]))):
            if limit['document'] and limit['document'] != drawing['document']:
                continue
            recipients = _drawing_audience(limit['actors'])
            if not recipients or recipients & CUSTODY_UNKNOWN_ROLE:
                continue
            rule = Constraint('access', 'drawing_audience', source, '敏感圖面限定的收件人',
                              (drawing['document'], recipients, drawing[0]))
        else:
            continue
        rules[index] = rule, start
        consumed.add(index + 1)
    return rules, consumed


def _revises_access_boundary(new, old):
    if new.key != old.key or not DISCLOSURE_REDRAFT.match(_norm(new.source)):
        return False
    if new.key == 'credential_custody':
        return (new.value.document, new.value.scope) == (old.value.document, old.value.scope)
    if new.key == 'drawing_audience':
        return new.value[0] == old.value[0] and new.value[2] == old.value[2]
    return False


def _custody_status(required, sections, draft):
    statuses = []
    for index, part in enumerate(sections):
        text = part[1]
        if not _operative_term(text):
            continue
        tentative = bool(_question_after(draft, part) or HEDGED.search(text) or QUESTION.search(text))
        flow = _custody_transfer(text)
        if flow and required.scope and flow.scope and flow.scope != required.scope:
            continue
        if not flow or flow.document != required.document:
            if (tentative and (document := re.search(CUSTODY_CREDENTIAL, text))
                    and document['document'].replace('的', '') == required.document and CUSTODY_TRANSFER_SIGNAL.search(text)):
                statuses.append('uncertain')
            continue
        if tentative:
            statuses.append('uncertain')
            continue
        if (flow.issuer and flow.issuer != required.issuer
                or flow.recipient != required.recipient and flow.recipient not in CUSTODY_UNKNOWN_ROLE
                or flow.method in {'post', 'relay'} and required.method == 'onsite'):
            return 'conflict'
        follow = sections[index + 1] if index + 1 < len(sections) else None
        withholding = bool(_adjacent_access_boundary(draft, part, follow)
                           and _authorized_pair_clause(draft, follow) and CUSTODY_WITHHOLD.fullmatch(follow[1]))
        exact = (flow.issuer == required.issuer and flow.recipient == required.recipient
                 and (not required.method or flow.method == required.method))
        statuses.append('preserved' if exact and (flow.sole or withholding) else 'uncertain')
    return _result(statuses)


def _drawing_audience_status(required, sections, draft):
    document, allowed, _ = required
    related, confirmed = False, False
    for index, part in enumerate(sections):
        text = part[1]
        if not _operative_term(text):
            continue
        previous = sections[index - 1] if index else None
        prior_attachment = (DRAWING_ATTACHMENT.fullmatch(previous[1])
                            if _adjacent_access_boundary(draft, previous, part) and _authorized_pair_clause(draft, previous) else None)
        current = re.search(DRAWING_OBJECT, text)
        if current and current['document'] != document:
            continue
        if not current and (not prior_attachment or prior_attachment['document'] != document):
            continue
        fragment = text[current.end():] if current else text
        limit = DRAWING_AUDIENCE_LIMIT.fullmatch(text) or DRAWING_AUDIENCE_LIMIT.fullmatch(fragment)
        transfer = limit or DRAWING_READER_DELIVERY.fullmatch(fragment)
        related |= bool(transfer or DRAWING_ATTACHMENT.fullmatch(text))
        if not transfer or _question_after(draft, part) or HEDGED.search(text) or QUESTION.search(text):
            continue
        recipients = _drawing_audience(transfer['actors'])
        explicit = recipients - CUSTODY_UNKNOWN_ROLE
        if '指定場勘技師' in allowed:
            explicit -= DRAWING_GENERIC_TECH
        if explicit - allowed:
            return 'conflict'
        if limit and recipients == allowed:
            confirmed = True
    if confirmed:
        return 'preserved'
    return 'uncertain' if related else 'missing'


def _disclosure_document(raw):
    if UNPARSED_PERMISSION_QUOTE in raw:
        return None
    if SIZE_COUNT_SUMMARY.fullmatch(raw):
        return '尺碼總數'
    if PRIVATE_FITTING_RECORD.fullmatch(raw):
        return '個人試衣表'
    if not (NAMED_ACCESS_DOCUMENT.search(raw) or DATA_WORD.search(raw) or PERMISSION_DOCUMENT.search(raw)
            or ACCESS_CREDENTIAL_OBJECT.search(raw) or re.fullmatch(INSPECTION_DEVICE, raw)
            or DISCLOSURE_ARTIFACT.search(raw) or RETENTION_DOCUMENT.search(raw)):
        return None
    return _comparison_text(raw).replace('《', '').replace('》', '').replace('裁去', '裁掉')


def _disclosure_parse(text, patterns):
    text = DISCLOSURE_REDRAFT.sub('', QUOTES.sub(_permission_quote_label, text)).removesuffix('嗎')
    for pattern in patterns:
        match = pattern.fullmatch(text)
        if not match or not (document := _disclosure_document(match['document'])):
            continue
        fields = match.groupdict()
        recipient = fields.get('recipient')
        if recipient:
            recipient = DISCLOSURE_RECIPIENT_ALIAS.get(recipient, recipient)
        verb = match['action']
        if re.fullmatch(DISCLOSURE_CHANGE, verb):
            action = 'write'
        elif verb in {'開放', '分享'} or re.fullmatch(DISCLOSURE_SHARE, verb):
            action = 'share'
        elif verb in {'用', '使用'}:
            action = 'demo_use'
        elif re.fullmatch(DISCLOSURE_VIEW, verb) or re.fullmatch(INSPECT_DEVICE, verb):
            action = 'read'
        else:
            action = 'transfer'
        place = _comparison_text(fields['place']) if fields.get('place') else None
        return Disclosure(document, recipient, action, limited=bool(fields.get('only')), place=place)
    return None


def _implicit_credential_denial(text):
    denial = _disclosure_parse(text, (HANDOFF_CREDENTIAL_DENIAL,))
    return denial if denial and ACCESS_CREDENTIAL_OBJECT.search(denial.document) else None


def _contextual_credential_denials(content, sections, site_facts):
    denials = {}
    for index, (leading, trailing) in enumerate(zip(sections, sections[1:])):
        site = site_facts[index]
        start = leading[2]
        if (not SITE_CONTINUATION_GAP.fullmatch(content[start + len(leading[0]):trailing[2]])
                or any(_question_after(content, part) or HEDGED.search(part[1]) for part in (leading, trailing))):
            continue
        if not (denial := _implicit_credential_denial(trailing[1])):
            continue
        if site and not site.tentative and site.mode in {'allowed', 'actor_only'}:
            denials[index + 1] = replace(denial, recipient=site.actor), start
        elif inspection := _disclosure_parse(leading[1], (LIMITED_DEVICE_INSPECTION,)):
            denials[index + 1] = replace(denial, recipient=inspection.recipient), start
    return denials


def _disclosure_read_scope(text):
    if grant := _disclosure_parse(text, DISCLOSURE_READ_SCOPES):
        return replace(grant, action='exclusive_read')
    return None


def _disclosure_retention(text):
    text = re.sub(r'(?:只能|僅能|只可)由', '只由', DISCLOSURE_REDRAFT.sub('', text))
    location = RETAINED_BY.fullmatch(text) or RETAINED_AT.fullmatch(text)
    if not location or not (raw := _disclosure_document(location['document'])):
        return None
    if not (raw.startswith(('原始', '完整', '未', '帶有', '含有')) or SENSITIVE_DATA.search(raw)):
        return None
    if retention := _retained_document(text, expected=raw):
        document, holder = retention
        if holder:
            return Disclosure(document, holder, 'retain')
    return None


def _paired_disclosures(content, sections):
    constraints, alternatives = {}, {}
    explicit_denials = [_disclosure_parse(part[1], DISCLOSURE_RESTRICTIONS) for part in sections]
    scoped_denials = [denial or _disclosure_parse(part[1], DISCLOSURE_PAIR_DENIALS)
                      or _disclosure_parse(part[1], (CLOSED_DISCLOSURE,)) or _implicit_credential_denial(part[1])
                      or _disclosure_read_scope(part[1]) or _disclosure_retention(part[1])
                      for part, denial in zip(sections, explicit_denials)]
    allowed = [_disclosure_parse(part[1], DISCLOSURE_ALTERNATIVES) for part in sections]
    optional_recipients = DISCLOSURE_RELATIVE_RECIPIENTS | {None}
    for first, (leading, trailing) in enumerate(zip(sections, sections[1:])):
        second = first + 1
        if first in constraints or first in alternatives:
            continue
        if any(_question_after(content, part) or HEDGED.search(part[1]) for part in (leading, trailing)):
            continue
        start = leading[2]
        if not VERSION_PERMISSION_LINK.fullmatch(content[start + len(leading[0]):trailing[2]]):
            continue
        for denial_index, alternate_index in ((first, second), (second, first)):
            alternate = allowed[alternate_index]
            if not alternate:
                continue
            denial = (scoped_denials if alternate.limited else explicit_denials)[denial_index]
            if not denial or denial.action == 'write' or denial.document == alternate.document:
                continue
            recipients = {denial.recipient, alternate.recipient} - optional_recipients
            if len(recipients) == 1:
                recipient, = recipients
                if denial.action not in {'retain', 'exclusive_read'}:
                    denial = replace(denial, recipient=recipient)
                    if not alternate.place:
                        alternate = replace(alternate, recipient=recipient)
                elif alternate.recipient in optional_recipients:
                    # The keeper's identity is not a recipient for the redacted copy.
                    alternate = replace(alternate, recipient=None)
            elif len(recipients) != 2 or not alternate.limited:
                continue
            source = content[start:trailing[2] + len(trailing[0])]
            value = denial, alternate
            rule = Constraint('access', 'document_disclosure', source, '資料的對外提供限制', value)
            constraints[denial_index] = rule, start
            alternatives[alternate_index] = alternate
            break
    return constraints, alternatives


def _panel_rules(content, sections):
    rules = {}
    for index, part in enumerate(sections):
        raw, text, start = part
        login = PANEL_LOGIN.fullmatch(text)
        if (not login or not login['denial'] or _question_after(content, part)
                or HEDGED.search(text) or QUOTES.search(text) or PAST_ROUTINE.search(text)):
            continue
        restriction = PanelRestriction(login['panel'], login['actor'])
        first = index
        if index:
            previous, prior, position = sections[index - 1]
            if (CHECKPOINT_GAP.fullmatch(content[position + len(previous):start])
                    and not (_question_after(content, sections[index - 1]) or HEDGED.search(prior)
                             or QUOTES.search(prior) or _prohibition(prior))):
                allowed = _disclosure_parse(prior, DISCLOSURE_GRANTS)
                if (allowed and allowed.action == 'read' and allowed.recipient == restriction.forbidden
                        and allowed.document != restriction.panel):
                    first = index - 1
                    restriction = replace(restriction, allowed_read=allowed)
                elif index >= 2 and REAFFIRMED_SCOPE.fullmatch(prior):
                    earlier, history, origin = sections[index - 2]
                    control = SCHEDULE_CONTROL.fullmatch(history)
                    area = re.sub(r'(?:面板|控制台|管理後台|管理介面)$', '', restriction.panel)
                    if (control and control['past'] and area in control['schedule']
                            and control['actor'] != restriction.forbidden
                            and CHECKPOINT_GAP.fullmatch(content[origin + len(earlier):position])):
                        first = index - 2
                        restriction = replace(restriction, schedule_control=(control['actor'], control['schedule']))
        source_start = sections[first][2]
        source = content[source_start:start + len(raw)]
        rules[index] = Constraint('access', 'panel_login', source, '限制面板登入及操作權限', restriction), source_start
    return rules


def _panel_status(rule, sections, draft):
    confirmed_login = confirmed_control = confirmed_read = relevant = False
    addressee = None
    for part in sections:
        text = part[1]
        if QUOTES.search(text) or REPORTED.search(text) or TRADE_OTHER_SCOPE.match(text):
            continue
        if not addressee and (salutation := PANEL_SALUTATION.fullmatch(text)):
            addressee = salutation['actor']
        tentative = _question_after(draft, part) or HEDGED.search(text)
        if rule.schedule_control:
            authority, schedule = rule.schedule_control
            control = SCHEDULE_CONTROL.fullmatch(text)
            grant = SCHEDULE_ACCESS_GRANT.fullmatch(text)
            if control and not control['past'] and control['schedule'] == schedule:
                relevant = True
                if not tentative and control['actor'] != authority:
                    return 'conflict'
                confirmed_control |= not tentative
            elif grant and grant['schedule'] == schedule:
                relevant = True
                actor = grant['actor']
                if actor in {'你', '您'}:
                    actor = addressee or (rule.forbidden if PANEL_VENDOR.search(rule.forbidden) else None)
                if not tentative and actor not in {authority, None}:
                    return 'conflict'
        if rule.allowed_read and _disclosure_parse(text, DISCLOSURE_GRANTS) == rule.allowed_read:
            relevant = True
            confirmed_read |= not tentative
        if not (login := PANEL_LOGIN.fullmatch(text)) or login['panel'] != rule.panel:
            continue
        actor = login['actor']
        if actor in {'你', '您'}:
            actor = addressee or (rule.forbidden if PANEL_VENDOR.search(rule.forbidden) else None)
        if actor not in {rule.forbidden, None}:
            continue
        relevant = True
        if not tentative and actor == rule.forbidden:
            if not login['denial']:
                return 'conflict'
            confirmed_login = True
    if confirmed_login and (not rule.schedule_control or confirmed_control) and (not rule.allowed_read or confirmed_read):
        return 'preserved'
    return 'uncertain' if relevant else 'missing'


def _pickup_owner(text):
    for pattern in PICKUP_OWNER_ONLY:
        if match := pattern.fullmatch(text):
            return match['owner']
    return None


def _scoped_disclosures(content, sections):
    rules, consumed = {}, set()
    for index, (first, second) in enumerate(zip(sections, sections[1:])):
        if index in consumed or index in rules:
            continue
        start = first[2]
        if (not VERSION_PERMISSION_LINK.fullmatch(content[start + len(first[0]):second[2]])
                or any(_question_after(content, part) or HEDGED.search(part[1]) or QUOTES.search(part[1])
                       or PAST_ROUTINE.search(part[1]) for part in (first, second))):
            continue
        source = content[start:second[2] + len(second[0])]
        for grant, closure in ((first[1], second[1]), (second[1], first[1])):
            if (allowed := CONSENTED_TRANSCRIPT_ACCESS.fullmatch(grant)) and (retained := MEDIA_RETENTION.fullmatch(closure)):
                value = (*allowed.group('recipient', 'consenter', 'document'), retained['holder'])
                rule = Constraint('access', 'consented_transcript', source, '只開放已同意公開的逐字稿', value)
            elif ((locker := LOCKER_NUMBER_ACCESS.fullmatch(grant)) and locker['extent']
                  and locker['extent'] not in LOCKER_ALL and (owner := _pickup_owner(closure))):
                rule = Constraint('access', 'private_pickup_record', source, '櫃號與本人領物紀錄權限', (locker['actor'], owner))
            elif ((preview := SITE_PREVIEW_ONLY.fullmatch(SITE_REVISION.sub('', grant)))
                  and (room := _site_access(closure)) and room.mode == 'only' and not room.tentative
                  and room.place != preview['place']):
                rule = Constraint('access', 'site_preview', source, '現場預覽地點與房間進出限制', (preview['place'], room))
            else:
                continue
            rules[index + 1] = rule, start
            consumed.add(index)
            break
    return rules, consumed


def _consented_transcript_status(value, sections, draft):
    recipient, consenter, document, holder = value
    allowed = retained = relevant = False
    for part in sections:
        text = part[1]
        if QUOTES.search(text) or REPORTED.search(text) or TRADE_OTHER_SCOPE.match(text):
            continue
        tentative = _question_after(draft, part) or HEDGED.search(text)
        if (access := CONSENTED_TRANSCRIPT_ACCESS.fullmatch(text)) and access['document'] == document:
            relevant = True
            allowed |= not tentative and access['recipient'] == recipient and access['consenter'] == consenter
        elif UNPROVEN_TRANSCRIPT.search(text):
            relevant = True
        if retention := MEDIA_RETENTION.fullmatch(text):
            relevant = True
            retained |= not tentative and retention['holder'] == holder
        elif OTHER_MEDIA.search(text) and MEDIA_RELEASE.search(text):
            relevant = True
            if not (tentative or _prohibition(text) or FIELD_WITHHOLDING.search(text)):
                return 'conflict'
    if allowed and retained:
        return 'preserved'
    return 'uncertain' if relevant else 'missing'


def _private_pickup_status(value, sections, draft):
    manager, owner = value
    locker_preserved = owner_preserved = relevant = False
    for part in sections:
        text = part[1]
        if QUOTES.search(text) or REPORTED.search(text) or TRADE_OTHER_SCOPE.match(text):
            continue
        tentative = _question_after(draft, part) or HEDGED.search(text)
        if locker := LOCKER_NUMBER_ACCESS.fullmatch(text):
            relevant = True
            if not tentative and locker['actor'] == manager:
                if locker['extent'] in LOCKER_ALL:
                    return 'conflict'
                locker_preserved |= bool(locker['extent'])
        if actual_owner := _pickup_owner(text):
            relevant = True
            owner_preserved |= not tentative and actual_owner == owner
        elif (PUBLIC_PICKUP_FIELD.search(text) and (MANAGER_VIEW.search(text) or manager in text)
              and VISIBLE_FIELD.search(text)):
            relevant = True
            if not (tentative or _prohibition(text) or FIELD_WITHHOLDING.search(text)):
                return 'conflict'
    if locker_preserved and owner_preserved:
        return 'preserved'
    return 'uncertain' if relevant else 'missing'


def _site_preview_status(value, sections, draft, facts):
    place, room = value
    entry = _site_access_status((room, None), facts)
    if entry == 'conflict':
        return entry
    states = []
    for part in sections:
        text = SITE_REVISION.sub('', part[1])
        if TRADE_OTHER_SCOPE.match(text) or _prohibition(text):
            continue
        preview = SITE_PREVIEW_ONLY.fullmatch(text.removesuffix('嗎')) or SITE_BRING_PREVIEW.fullmatch(text)
        if not preview:
            continue
        if _question_after(draft, part) or HEDGED.search(text):
            states.append('uncertain')
        elif preview['place'] != place:
            return 'conflict'
        else:
            states.append('preserved')
    viewed = _result(states)
    if viewed == entry == 'preserved':
        return 'preserved'
    return 'uncertain' if viewed != 'missing' or entry != 'missing' else 'missing'


def _matches_limited_receipt(required, actual):
    return (actual.document == required.document and actual.action == required.action
            and (not required.recipient or actual.recipient == required.recipient)
            and (not required.place or actual.place == required.place))


def _remaining_disclosure_receipt(rule, location):
    if rule.key != 'document_disclosure' or not rule.value[1] or not rule.value[1].limited:
        return None
    denial, receipt = rule.value
    if not receipt.recipient or receipt.recipient == denial.recipient:
        return None
    for source, text, offset in _review_sections(rule.source):
        candidate = _disclosure_parse(text, DISCLOSURE_ALTERNATIVES)
        if not candidate or not candidate.limited or candidate.document != receipt.document:
            continue
        start = location['start'] + offset
        remaining = Constraint('access', 'limited_receipt', source, '可收到的資料範圍', receipt)
        return remaining, {**location, 'start': start, 'end': start + len(source)}
    return None


def _limited_receipt_status(required, sections, draft):
    states = []
    for part in sections:
        text = part[1]
        receipt = _disclosure_parse(text, DISCLOSURE_ALTERNATIVES) or _disclosure_parse(text, DISCLOSURE_GRANTS)
        if receipt and _matches_limited_receipt(required, receipt):
            definite = receipt.limited and not (_question_after(draft, part) or HEDGED.search(text))
            states.append('preserved' if definite else 'uncertain')
    return _result(states)


def _grants_denied_access(denial, grant):
    if denial.action == 'write':
        return grant.action == 'write'
    if denial.action == 'transfer':
        return grant.action in {'transfer', 'share'}
    return grant.action in {'read', 'share', 'transfer'}


def _continued_device_denial(sections, draft, index):
    if not index:
        return None
    prior, first, start = sections[index - 1]
    _, text, next_start = sections[index]
    if (not SITE_CONTINUATION_GAP.fullmatch(draft[start + len(prior):next_start])
            or _question_after(draft, sections[index - 1]) or HEDGED.search(first)):
        return None
    device = INTERNAL_DEVICE_CONTROL.fullmatch(first)
    continuation = DEVICE_CLOSURE_CONTINUATION.fullmatch(text.removesuffix('嗎'))
    if device and continuation:
        recipient = continuation['recipient']
        return Disclosure(_comparison_text(device['document']), DISCLOSURE_RECIPIENT_ALIAS.get(recipient, recipient), 'share')
    return None


def _disclosure_status(value, sections, draft, credential_denials, draft_pairs):
    denial, alternative = value
    paired_denials, paired_alternatives = draft_pairs if alternative is not None else ({}, {})
    states = []
    alternative_present = alternative is None
    bounded = alternative is not None and alternative.limited
    credential = bool(ACCESS_CREDENTIAL_OBJECT.search(denial.document))
    device = bool(re.fullmatch(INSPECTION_DEVICE, denial.document))
    exclusive_readers = (set(DISCLOSURE_ROLES.split(denial.recipient or ''))
                         if denial.action == 'exclusive_read' else set())
    for index, part in enumerate(sections):
        text = part[1]
        tentative = _question_after(draft, part) or bool(HEDGED.search(text))
        paired = paired_denials.get(index)
        deny = paired[0].value[0] if paired else _disclosure_parse(text, DISCLOSURE_RESTRICTIONS)
        if device and not deny:
            deny = _continued_device_denial(sections, draft, index)
        if not deny and index in credential_denials:
            deny = credential_denials[index][0]
        if not deny and credential:
            withheld = _disclosure_parse(text, (CREDENTIAL_WITHHOLDING,))
            if withheld and withheld.document == denial.document:
                deny = replace(withheld, recipient=denial.recipient)
        if bounded and not deny:
            deny = _disclosure_parse(text, DISCLOSURE_PAIR_DENIALS)
            if not deny and (closed := _disclosure_parse(text, (CLOSED_DISCLOSURE,))):
                deny = replace(closed, recipient=denial.recipient)
        if deny and deny.document == denial.document and denial.action not in {'retain', 'exclusive_read'}:
            covers_scope = (deny.recipient == denial.recipient and (deny.action == denial.action
                            or (deny.action == 'share' and denial.action in {'read', 'transfer'})))
            states.append('preserved' if covers_scope and not tentative else 'uncertain')
            continue
        if exclusive_readers and (scope := _disclosure_read_scope(text)) and scope.document == denial.document:
            actual_readers = set(DISCLOSURE_ROLES.split(scope.recipient or ''))
            if not tentative and actual_readers - exclusive_readers:
                return 'conflict'
            states.append('preserved' if not tentative and actual_readers == exclusive_readers else 'uncertain')
            continue
        if denial.action == 'retain':
            retained_scope = _disclosure_retention(text)
            if retained_scope and retained_scope.document == denial.document:
                states.append('preserved' if not tentative and retained_scope.recipient == denial.recipient else 'uncertain')
                continue
        elif denial.action != 'exclusive_read':
            retained = _retained_document(text, expected=denial.document)
            if (retained and denial.document in {retained[0], _disclosure_document(retained[0])}
                    and INSIDE_RETAINER.fullmatch(retained[1])):
                states.append('preserved' if not tentative and denial.action != 'write' else 'uncertain')
                continue
        allowed = paired_alternatives.get(index) or _disclosure_parse(text, DISCLOSURE_ALTERNATIVES)
        grant = allowed if bounded and allowed else _disclosure_parse(text, DISCLOSURE_GRANTS) or allowed
        if not grant:
            continue
        same_bounded_alternative = bounded and grant.limited and _matches_limited_receipt(alternative, grant)
        same_place = alternative and alternative.place and _matches_limited_receipt(alternative, grant)
        if not tentative and (grant == alternative or same_bounded_alternative or same_place):
            alternative_present = True
        if grant.document == denial.document or DISCLOSURE_COPY.sub('', grant.document) == denial.document:
            if denial.action == 'retain':
                forbidden_recipient = grant.recipient not in {None, denial.recipient}
            elif exclusive_readers:
                forbidden_recipient = bool(grant.recipient and (
                    grant.recipient not in exclusive_readers or grant.action != 'read'))
            else:
                forbidden_recipient = grant.recipient == denial.recipient
                if bounded and grant.recipient and not forbidden_recipient:
                    continue
            if forbidden_recipient and not tentative and _grants_denied_access(denial, grant):
                return 'conflict'
            states.append('uncertain')
        elif DISCLOSURE_VARIANT.sub('', grant.document) == denial.document:
            states.append('uncertain')
        elif credential:
            unspecified = grant.document.removeprefix('的')
            possible_recipient = (grant.recipient == denial.recipient
                                  or {grant.recipient, denial.recipient} <= DELIVERY_ROLES)
            if possible_recipient and ACCESS_CREDENTIAL.fullmatch(unspecified) and denial.document.endswith(unspecified):
                states.append('uncertain')
    if not alternative_present and 'preserved' in states:
        return 'uncertain'
    if alternative is not None and alternative_present and not states:
        return 'uncertain'
    return _result(states)


def _document_permission_status(required, proposed):
    same_document = required.document == proposed.document
    if proposed.denied:
        if same_document and required.recipients & proposed.recipients and required.actions & proposed.actions:
            return 'uncertain' if proposed.tentative else 'conflict'
        return None
    if not same_document:
        objects = {proposed.document, *SCOPE_LIST.split(proposed.document)}
        if not any(required.document in {item, DOCUMENT_COPIES.sub('', item)} for item in objects):
            if not _original_document_version(required.document):
                return None
            family = _document_family(required.document)
            related = [item for item in objects if not ALTERNATE_DOCUMENT_PREFIX.search(item)
                       and _document_family(item) == family]
            if not related:
                return None
            if (not proposed.tentative and any(_original_document_version(item) for item in related)
                    and (proposed.recipients - required.recipients or proposed.actions - required.actions)):
                return 'conflict'
            return 'uncertain'
    if proposed.recipients - required.recipients or proposed.actions - required.actions:
        return 'uncertain' if proposed.tentative else 'conflict'
    if (same_document and proposed.exclusive and not proposed.tentative
            and proposed.recipients == required.recipients and proposed.actions == required.actions):
        return 'preserved'
    return 'uncertain'


def _document_family(document):
    base = ORIGINAL_DOCUMENT_PREFIX.sub('', document)
    base = ALTERNATE_DOCUMENT_PREFIX.sub('', base)
    return DOCUMENT_COPIES.sub('', base)


def _original_document_version(document):
    return ORIGINAL_DOCUMENT_PREFIX.search(document) or ORIGINAL_DOCUMENT_SUFFIX.search(document)


def _related_document_versions(original, alternate):
    if not _original_document_version(original):
        return False
    if not ALTERNATE_DOCUMENT_PREFIX.search(alternate):
        return False
    before, after = map(_document_family, (original, alternate))
    return bool(before and before == after or ALTERNATE_REFERENCE.fullmatch(alternate)
                or MEDIA_ORIGINAL.search(before) and MEDIA_TRANSCRIPT.search(after))


def _document_version_constraints(content, sections):
    """Keep a linked version and audience policy cited in the user's exact words."""
    constraints = {}
    permissions = [_document_permission(section[1], question=_question_after(content, section), allow_bare_delivery=True)
                   for section in sections]
    for first, (left, right) in enumerate(zip(permissions, permissions[1:])):
        if first in constraints or not left or not right or left.tentative or right.tentative:
            continue
        original, alternate = (left, right) if left.exclusive else (right, left)
        if not original.exclusive or original.recipients & alternate.recipients:
            continue
        raw, _, start = sections[first]
        next_raw, _, next_start = sections[first + 1]
        if not VERSION_PERMISSION_LINK.fullmatch(content[start + len(raw):next_start]):
            continue
        source = content[start:next_start + len(next_raw)]
        if not (alternate.recipient_only and _related_document_versions(original.document, alternate.document)):
            if (not alternate.exclusive and original.actions == alternate.actions == {'read'}
                    and PROTECTED_LOOKUP_OBJECT.search(original.document)
                    and LOOKUP_REFERENCE_VIEW.search(alternate.document)):
                index = first if original is left else first + 1
                rule = Constraint('access', 'document_permission', source, '限制查閱指定的原始記錄或欄位', original)
                constraints[index] = (rule, start)
            continue
        for index, permission in ((first, left), (first + 1, right)):
            if permission.exclusive:
                rule = Constraint('access', 'document_permission', source, '原件的對象與作業權限', permission)
            else:
                rule = Constraint('access', 'recipient_document_permission', source, '收件人僅可取得指定版本',
                                  (permission, original.document))
            constraints[index] = (rule, start)
    return constraints


# These views differ in both content and name. Matching a generic "summary" would
# let an unrelated document satisfy the recipient's side of a disclosure rule.
AUDIENCE_VIEWS = tuple((family, re.compile(original), re.compile(view)) for family, original, view in (
    ('attendance', r'(?:完整(?:的)?|報名|學員)?名冊', r'(?:各班|每班)(?:總)?人數'),
    ('fitting', r'有(?:真名|姓名)的尺寸(?:表|明細)', r'代號版'),
    ('visitor_count', r'(?:含訪客出入紀錄的)?測試影片', r'(?:沒有|不含|無)畫面的人流計數'),
    ('allergy', r'詳細(?:的)?過敏表', r'餐點分類表'),
    ('intake', r'需求表', r'聯絡姓名'),
    ('electrical_layout', r'正式(?:的)?點位表', r'展位編號'),
    ('photos', r'(?:照片原檔|原始照片|照片原件)', r'(?:最後的|整理好的)相簿(?:連結)?'),
    ('printing', r'(?:原始排版檔|排版原檔)', r'最終\s*PDF'),
    ('account_level', r'(?:後台的?)?(?:管理者|管理員|管理)權限', r'(?:一般|普通)帳號'),
    ('utility_layout', r'整棟(?:的)?管線圖', r'公共區域(?:的)?平面圖'),
    ('plate_photo', r'(?:含有?車牌的原照|未裁切?的原照|完整照片)',
     r'(?:裁去|裁掉|遮蔽|遮住|去除)車牌(?:的)?(?:版本|照片)'),
))
AUDIENCE_PLATE_CONTEXT = re.compile(
    r'(?:這張|本次的)?(?:原照|原始照片|未裁照片)(?:有|含|包含|拍到|帶有)[^,，。；;]{0,24}車牌'
)
AUDIENCE_PLATE_REFERENCE = ('plate_photo', re.compile(r'完整版本'), re.compile(r'裁過的(?:版本)?'))
AUDIENCE_INTERNAL_LAYOUT = re.compile(
    r'(?P<holder>管委會|館方|校方|主辦單位)(?:的)?整棟(?:的)?管線圖(?:一律|仍然|仍)?不(?:會)?外發'
)
AUDIENCE_PREFIX = re.compile(r'(?:(?:本次|這次|這回的?|本回的?|目前|接下來|另外|先|仍|我方|我們|我|會|將|只|僅|把|將把|並|也|請|改成|改為)\s*)*')
AUDIENCE_ONLY = r'只(?:能|准)?|僅(?:限|可)?'
AUDIENCE_ACCESS = r'查看|查閱|挑片|查|看|讀'
AUDIENCE_HANDOFF = r'寄給|傳給|發給|轉交給?|提供給?|交給|送給|發送給'
AUDIENCE_ACCOUNT_VERBS = re.compile(
    rf'^(?P<actor>[^,，。；;]{{1,22}}?)(?P<only>{AUDIENCE_ONLY})?'
    r'(?:須|應|可能|會|可(?:以)?|不會|不能|不可|不得)?(?P<verb>用|使用|登入)(?:的)?$'
)
AUDIENCE_ACTOR = r'[\w]{1,22}?'
AUDIENCE_FRONT = re.compile(
    rf'(?P<actor>{AUDIENCE_ACTOR})(?:那邊)?(?:這次|本次)?(?:我們|我方|我)?'
    rf'(?P<only>{AUDIENCE_ONLY})?(?:還|也)?(?:可以|能夠|可|能|會|先|已經|要|須|不會|不得|不能|不可)?'
    rf'(?P<verb>{AUDIENCE_ACCESS}|{AUDIENCE_HANDOFF}|拿到|拿|收到的是|收到|收|給|取得)'
)
AUDIENCE_BACK = re.compile(
    rf'(?:隨(?:這封)?回信)?(?:也|還|會|要|改|仍|將|先)*'
    rf'(?P<only>{AUDIENCE_ONLY})?(?:會|應|能|可以|可|先|不會|不得|不能|不可)?'
    rf'(?P<verb>{AUDIENCE_HANDOFF}|開給|給|讓|由|留在|留給)'
    rf'(?P<actor>{AUDIENCE_ACTOR})(?P<individual>本人|一個人)?'
    rf'(?P<suffix>(?:做)?(?:{AUDIENCE_ACCESS})|(?:內部)?(?:留存|保管|保留))?(?:就好|即可)?'
)
AUDIENCE_NEGATION = re.compile(r'不會|不得|不能|不可')
AUDIENCE_ACTOR_ALIASES = {
    '負責點名的助教': '點名助教',
    '實際打版的人': '打版師傅',
    '管委會主委': '社區主委',
    '到場施工的電工': '到場電工',
    '其餘人員': '其他人',
    '我們社辦': '社辦',
    '我們的社辦': '社辦',
    '我方社辦': '社辦',
    '新接案的工程師': '接手的工程師',
}
AUDIENCE_VAGUE_ACTORS = {'你', '您', '你們', '您們', '他們', '對方', '本人', '大家', '主委', '窗口'}
AUDIENCE_NAMED_REMAINDER = {'其他工作人員', '其他聯絡人'}


@dataclass(frozen=True)
class AudienceGrant:
    family: str
    version: str
    actor: str
    action: str
    exclusive: bool
    tentative: bool
    denied: bool


def _audience_grant(section, content, *, photo_reference=False):
    _, text, _ = section
    if not _operative_term(text):
        return None
    tentative = bool(_question_after(content, section) or HEDGED.search(text) or QUESTION.search(text))
    authored = re.sub(r'是否(?:可)?', '可', text) if tentative else text
    if retention := AUDIENCE_INTERNAL_LAYOUT.fullmatch(authored):
        return AudienceGrant('utility_layout', 'original', retention['holder'], 'retain', True, tentative, False)
    versions = (*AUDIENCE_VIEWS, AUDIENCE_PLATE_REFERENCE) if photo_reference else AUDIENCE_VIEWS
    for family, original, view in versions:
        for version, form in (('original', original), ('view', view)):
            for match in form.finditer(authored):
                before = authored[:match.start()].strip()
                after = authored[match.end():].strip()
                front = AUDIENCE_FRONT.fullmatch(before) if after in {'', '就好', '即可'} else None
                back = AUDIENCE_BACK.fullmatch(after) if AUDIENCE_PREFIX.fullmatch(before) else None
                account = (AUDIENCE_ACCOUNT_VERBS.fullmatch(before)
                           if family == 'account_level' and after in {'', '就好', '即可'} else None)
                grant = front or back or account
                if not grant:
                    continue
                actor = grant['actor']
                verb = grant['verb']
                suffix = (back['suffix'] or '') if back else ''
                if re.search(r'各自|(?:還|也|只|又)$', actor):
                    continue
                if family == 'account_level':
                    action = 'use'
                elif verb.startswith('留') or suffix.removeprefix('內部') in {'留存', '保管', '保留'}:
                    action = 'retain'
                elif verb == '開給' or re.fullmatch(AUDIENCE_ACCESS, verb) or (
                        verb in {'給', '由', '讓'} and suffix):
                    action = 'read'
                elif verb in {'由', '讓'}:
                    continue
                else:
                    action = 'deliver'
                exclusive = bool(grant.groupdict().get('only') or (back and back['individual']) or action == 'retain')
                if before.endswith(('只', '僅')):
                    exclusive = True
                actor = AUDIENCE_ACTOR_ALIASES.get(actor, actor)
                denied = bool(AUDIENCE_NEGATION.search(grant.string[:grant.start('verb')]))
                return AudienceGrant(family, version, actor, action, exclusive, tentative, denied)
    return None


def _audience_known_actor(grant):
    return grant.actor not in AUDIENCE_VAGUE_ACTORS or (
        grant.family == 'account_level' and grant.actor == '窗口'
    )


def _audience_grants(content, sections):
    photo_references = set()
    for index, (leading, following) in enumerate(zip(sections, sections[1:])):
        if (AUDIENCE_PLATE_CONTEXT.fullmatch(leading[1]) and _authorized_pair_clause(content, leading)
                and _adjacent_access_boundary(content, leading, following)):
            photo_references.add(index + 1)
            if index + 2 < len(sections) and _adjacent_access_boundary(content, following, sections[index + 2]):
                photo_references.add(index + 2)
    grants = [_audience_grant(part, content, photo_reference=index in photo_references)
              for index, part in enumerate(sections)]
    return grants, photo_references


def _audience_split_constraints(content, sections, version_constraints):
    linked, consumed = {}, set()
    grants, photo_references = _audience_grants(content, sections)
    for index, (left, right) in enumerate(zip(grants, grants[1:])):
        if index in consumed or index in version_constraints or index + 1 in version_constraints:
            continue
        if not left or not right or left.family != right.family or left.version == right.version:
            continue
        original, view = (left, right) if left.version == 'original' else (right, left)
        if (not original.exclusive or original.actor == view.actor
                or any(grant.tentative or grant.denied or not _audience_known_actor(grant)
                       or re.search(r'或|與|等人|及|和|並|跟', grant.actor) for grant in (left, right))):
            continue
        raw, _, start = sections[index]
        next_raw, _, next_start = sections[index + 1]
        if not VERSION_PERMISSION_LINK.fullmatch(content[start + len(raw):next_start]):
            continue
        if (original.family == 'plate_photo' and index in photo_references and index
                and AUDIENCE_PLATE_CONTEXT.fullmatch(sections[index - 1][1])):
            start = sections[index - 1][2]
        source = content[start:next_start + len(next_raw)]
        rule = Constraint('access', 'audience_split', source, '原件與摘要的收件人及權限須分開', (original, view))
        linked[index] = (rule, start)
        consumed.add(index + 1)
    return linked, consumed


def _audience_split_status(required, proposals):
    original, view = required
    confirmed = set()
    related = False
    tentative_original = False
    for proposal in proposals:
        if proposal.family != original.family:
            continue
        related = True
        expected = original if proposal.version == 'original' else view
        exact_actor = proposal.actor == expected.actor
        if proposal.tentative or not _audience_known_actor(proposal):
            tentative_original |= proposal.version == 'original'
            continue
        if proposal.denied:
            if exact_actor and proposal.action == expected.action:
                return 'conflict'
            continue
        if proposal.version == 'original' and (not exact_actor or (
                proposal.action != original.action and proposal.action != 'read')):
            return 'conflict'
        within_view_audience = (expected == view and view.actor == '其他人'
                                and proposal.actor in AUDIENCE_NAMED_REMAINDER)
        if ((exact_actor or within_view_audience) and proposal.action == expected.action
                and (proposal.exclusive or expected == view)):
            confirmed.add(proposal.version)
    if confirmed == {'original', 'view'} and not tentative_original:
        return 'preserved'
    return 'uncertain' if related else 'missing'


def _recipient_document_status(required, original, proposed):
    if not proposed.recipients & required.recipients:
        return None
    if proposed.denied:
        return _document_permission_status(required, proposed)
    if proposed.document == required.document:
        if proposed.actions - required.actions:
            return 'uncertain' if proposed.tentative else 'conflict'
        if (proposed.recipient_only and not proposed.tentative and required.recipients <= proposed.recipients
                and required.actions == proposed.actions):
            return 'preserved'
        return 'uncertain'
    families = {_document_family(original), _document_family(required.document)} - {''}
    related = [name for name in [proposed.document, *SCOPE_LIST.split(proposed.document)]
               if name == original or _document_family(name) in families]
    if not related:
        return None
    return 'uncertain' if proposed.tentative or all(name in families for name in related) else 'conflict'


@dataclass(frozen=True)
class NamedUseRestriction:
    document: str
    purpose: str
    excluded: str = ''


def _purpose_text(text):
    text = re.sub(r'^貴(?=.{1,12}(?:室|館|組|所)內部)', '', text)
    return _comparison_text(text.replace('內部的', '內部'))


def _named_use(text):
    if match := NAMED_USE_STATEMENT.fullmatch(NAMED_USE_REFERENCE.sub('', text)):
        return _purpose_text(match['purpose']), bool(match['exclusive'] and match['exclusive'] != '用途為')
    return None


def _excluded_use(text):
    if match := NAMED_USE_DENIAL.fullmatch(NAMED_USE_REFERENCE.sub('', text)):
        return _purpose_text(match['denied'] or match['excluded'])
    return ''


def _named_use_rules(content, sections):
    rules = {}
    for index, section in enumerate(sections):
        raw, text, start = section
        outside = QUOTES.sub('引文', text)
        titles = list(NAMED_ACCESS_DOCUMENT.finditer(outside))
        if len(titles) != 1 or HEDGED.search(outside) or _question_after(content, section):
            continue
        title, = titles
        name = _comparison_text(title['name'])
        prefix, suffix = outside[:title.start()], outside[title.end():]
        if NEGATIVE.search(prefix):
            continue
        cited_start = start
        if index:
            previous_raw, previous_text, previous_start = sections[index - 1]
            gap = content[previous_start + len(previous_raw):start]
            if REVISAL.fullmatch(previous_text) and ADJACENT_FEE_CLAUSE.fullmatch(gap):
                cited_start = previous_start
        purpose = _named_use(suffix)
        if purpose and purpose[1]:
            source = content[cited_start:start + len(raw)]
            rules[index] = (Constraint('access', 'named_use', source, '具名資料的使用範圍', NamedUseRestriction(name, purpose[0])), cited_start)
            continue
        if index + 1 >= len(sections):
            continue
        next_section = sections[index + 1]
        next_raw, next_text, next_start = next_section
        if (not RETENTION_LINK.fullmatch(content[start + len(raw):next_start])
                or (not purpose and not NAMED_USE_CONTEXT.search(prefix)) or _question_after(content, next_section)):
            continue
        bound = QUOTES.sub('引文', next_text)
        if HEDGED.search(bound) or NAMED_ACCESS_DOCUMENT.search(bound):
            continue
        source = content[cited_start:next_start + len(next_raw)]
        referenced = _named_use(bound)
        excluded = _excluded_use(bound)
        if referenced and referenced[1] and NAMED_USE_REFERENCE.match(bound) and not suffix:
            value = NamedUseRestriction(name, referenced[0])
        elif excluded and (purpose or (suffix and NAMED_USE_CONTEXT.search(prefix))):
            value = NamedUseRestriction(name, purpose[0] if purpose else _purpose_text(suffix), excluded)
        else:
            continue
        rules[index + 1] = (Constraint('access', 'named_use', source, '具名資料的使用範圍', value), cited_start)
    return rules


def _named_use_status(rule, sections, draft):
    permitted = excluded = tentative = False
    previous = None
    for section in sections:
        _, text, start = section
        outside = QUOTES.sub('引文', text)
        titles = list(NAMED_ACCESS_DOCUMENT.finditer(outside))
        related = len(titles) == 1 and _comparison_text(titles[0]['name']) == rule.document
        continuation = previous and not titles and RETENTION_LINK.fullmatch(draft[previous[2] + len(previous[0]):start])
        previous = section if related else None
        if not related and not continuation:
            continue
        wording = outside[titles[0].end():] if related else outside
        use, denial = _named_use(wording), _excluded_use(wording)
        expands = NAMED_USE_EXPANSION.search(wording)
        uncertain = _question_after(draft, section) or HEDGED.search(wording.removeprefix('用途'))
        if uncertain:
            if use or denial or expands or NAMED_USE_VENUE.search(wording) or (rule.excluded and rule.excluded in wording):
                tentative = True
        elif expands:
            return 'conflict'
        elif use:
            purpose, only = use
            if ((rule.excluded and purpose == rule.excluded)
                    or (not rule.excluded and purpose != rule.purpose and (only or purpose not in rule.purpose))):
                return 'conflict'
            if purpose == rule.purpose and (only or rule.excluded):
                permitted = True
            else:
                tentative = True
        elif denial:
            if denial == rule.purpose:
                return 'conflict'
            if denial == rule.excluded:
                excluded = True
    if tentative:
        return 'uncertain'
    return 'preserved' if permitted and (not rule.excluded or excluded) else 'missing'


def _retained_document(text, expected=None):
    text = QUOTES.sub('引文', text)
    for pattern in (RETAINED_AT, RETAINED_BY, RETAINED_WITHOUT_DELIVERY, RETAINED_RECALL, RETAINED_INTERNAL_USE):
        match = pattern.fullmatch(text)
        if not match:
            continue
        raw = match['document']
        titles = list(NAMED_ACCESS_DOCUMENT.finditer(raw))
        if '引文' in raw or len(titles) > 1:
            continue
        document = _comparison_text(titles[0]['name'] if titles else raw)
        known_document = expected and _retention_document_key(document) == _retention_document_key(expected)
        if not (known_document or titles or DATA_WORD.search(raw) or SENSITIVE_DATA.search(raw)
                or RETENTION_DOCUMENT.search(raw)):
            continue
        place = _comparison_text(match.groupdict().get('place') or '')
        if re.fullmatch(r'(?:本)?(?:館|團|社|台)(?:方)?(?:內部|內|裡)?', place):
            place = re.sub(r'^本|(?:方)?(?:內部|內|裡)?$', '', place)
        elif re.fullmatch(r'(?:我(?:們|方)?|自己)(?:自己|這邊|內部)?', place):
            place = '我方'
        elif place == '家中':
            place = '家裡'
        return document, place
    return None


def _named_retention_rules(content, sections):
    limits = {}
    for index, (a, b) in enumerate(zip(sections, sections[1:])):
        gap = content[a[2] + len(a[0]):b[2]]
        if not RETENTION_LINK.fullmatch(gap) or any(_question_after(content, p) or HEDGED.search(p[1]) for p in (a, b)):
            continue
        for named, held, held_index in ((a, b, index + 1), (b, a, index)):
            text = QUOTES.sub('引文', named[1])
            title = NAMED_ACCESS_DOCUMENT.search(text)
            if not title or NEGATIVE.search(text[:title.start()]) or not NAMED_ACCESS_CUE.search(text[:title.start()]):
                continue
            retention = _retained_document(held[1])
            allowed = _comparison_text(title['name'])
            if retention and retention[0] != allowed:
                source = content[a[2]:b[2] + len(b[0])]
                value = (*retention, allowed)
                limits.setdefault(held_index, (Constraint('access', 'retained_document', source, '保留資料的交付限制', value), a[2]))
    for held_index, (recalled, _, held) in enumerate(zip(sections, sections[1:], sections[2:]), start=2):
        mention = RECALLED_PHOTO_TRANSFER.fullmatch(recalled[1])
        decision = RECALLED_PHOTO_HOLD.fullmatch(held[1])
        connection = content[recalled[2] + len(recalled[0]):held[2]]
        if not (mention and decision and HOLD_AFTER_RECALL.fullmatch(connection) and not _question_after(content, held)):
            continue
        if retention := _retained_document(mention['document'] + '留在' + decision['place']):
            source = content[recalled[2]:held[2] + len(held[0])]
            rule = Constraint('access', 'retained_document', source, '保留資料的交付限制', (*retention, ''))
            limits.setdefault(held_index, (rule, recalled[2]))
    return limits


def _retention_document_key(document):
    document = re.sub(r'(?:這|那|該)張(?=照片|相片|合照)', '', document)
    document = re.sub(r'^(?:各組的|裡面的)', '', document)
    document = re.sub(r'^(?:可|能)辨識', '辨識', document)
    document = re.sub(r'^(?:正式|實際)(?=.{1,16}帳號$)', '', document)
    document = re.sub(r'(?:本|這)階段$|目前$', '', document)
    document = document.replace('留存的', '的')
    return re.sub(r'(?:原表|原件|原檔|資料|文件)$', '', document)


def _mentions_retained_document(document, text, allowed):
    candidate = _comparison_text(NAMED_ACCESS_DOCUMENT.sub(
        lambda title: '允許文件' if _comparison_text(title['name']) == allowed else title['name'], text))
    if allowed not in document:
        candidate = candidate.replace(allowed, '允許文件')
    if document in candidate:
        return True
    core = _retention_document_key(document)
    return len(core) >= 4 and core in candidate


def _retained_document_status(value, sections, draft):
    document, place, allowed = value
    states = []
    previous = None
    for section in sections:
        text = QUOTES.sub('引文', section[1])
        retained = _retained_document(text, expected=document)
        same_document = retained and _retention_document_key(retained[0]) == _retention_document_key(document)
        refers_to_previous = previous and RETENTION_REFERENCE.search(text) and RETENTION_LINK.fullmatch(
            draft[previous[2] + len(previous[0]):section[2]])
        previous = section if same_document else None
        if not same_document and not refers_to_previous and not _mentions_retained_document(document, text, allowed):
            continue
        tentative = _question_after(draft, section) or HEDGED.search(text)
        if retained:
            if tentative or not same_document:
                states.append('uncertain')
            elif retained[1] == place or (not place and INSIDE_RETAINER.fullmatch(retained[1])):
                states.append('preserved')
            else:
                states.append('conflict' if OUTSIDE_RETAINER.search(retained[1]) else 'uncertain')
        elif (OUTBOUND_DOCUMENT.search(text) or (not allowed and PHOTO_ATTACHMENT.match(text))) and not _prohibition(text):
            if ALTERNATE_DOCUMENT_PREFIX.search(text):
                states.append('uncertain')
            else:
                states.append('uncertain' if tentative else 'conflict')
    return _result(states)


def _handling_scope(text):
    for mode, pattern in (('recipient', RECIPIENT_BOUND), ('location', KEEP_IN)):
        match = pattern.fullmatch(text)
        if match and (DATA_WORD.search(match['document']) or SENSITIVE_DATA.search(match['document'])):
            target = re.sub(r'(?:就好|即可|就行)$', '', match['target'])
            return mode, match['document'], target
    return None


def _referenced_posting(text):
    earlier, separator, later = text.partition(',')
    if not separator:
        return text, None
    mention = POSTING_ANTECEDENT.fullmatch(earlier)
    reference = POSTING_REFERENCE.match(later)
    if mention and reference and SENSITIVE_DATA.search(mention['document']):
        return mention['document'] + later[reference.end():], _comparison_text(mention['origin'])
    return text, None


def _posting_scope(text):
    authored = QUOTES.sub('引述', text)
    statement, origin = _referenced_posting(authored)
    proposed = POSTING_PREFIX.sub('', statement)
    for pattern in (POSTING_ASSET_FIRST, POSTING_CHANNEL_FIRST):
        match = pattern.fullmatch(proposed)
        if not match:
            continue
        document = match['document']
        if not (SENSITIVE_DATA.search(document) or DATA_WORD.search(document) or POSTING_ARTIFACT.search(document)):
            continue
        target = (_comparison_text(document), _comparison_text(match['channel']), origin)
        if HEDGED.search(authored):
            return target, 'uncertain'
        if match['deny'] or match.groupdict().get('deny_prefix'):
            return target, 'preserved'
        affirmative = match.groupdict().get('affirm') or _explicit_conflict(authored)
        return target, 'conflict' if affirmative else 'uncertain'
    return None


def _posting_documents(text):
    return {text, *(part for part in SCOPE_LIST.split(text) if part)}


def _posting_matches(rule, proposed, status):
    document, channel, origin = rule
    posted, new_channel, new_origin = proposed
    if channel != new_channel:
        return False
    mentions = _posting_documents(posted)
    if not origin:
        return document in mentions
    if new_origin:
        return origin == new_origin
    originals = {origin, *(origin + suffix for suffix in ('截圖', '的截圖', '畫面', '的畫面', '原圖'))}
    return bool(originals & mentions) or (status != 'preserved' and document in mentions)


def _review_sections(content, *, draft=False, resume_after=()):
    sections = _join_prerequisites(content, _clauses(content, draft=draft, resume_after=resume_after), draft_review=draft)
    joined = []
    for source, text, start in sections:
        if joined:
            before, prior_text, before_start = joined[-1]
            gap = content[before_start + len(before):start]
            combined = content[before_start:start + len(source)]
            if PLACEMENT_ROLE_LINK.fullmatch(gap) and PLACEMENT_ROLE.match(combined) and _placement_license_use(_norm(combined)):
                source, text, start = combined, _norm(combined), before_start
                joined.pop()
            elif (RETENTION_LINK.fullmatch(gap) and not _question_after(content, joined[-1])
                    and (WEIGHING_REFERENCE.fullmatch(text) or APPOINTMENT_TAIL.fullmatch(text))
                    and _appointment_dependency(QUOTES.sub(lambda m: 'x' * len(m[0]), _norm(combined)))):
                source, text, start = combined, _norm(combined), before_start
                joined.pop()
            elif ADJACENT_FEE_CLAUSE.fullmatch(gap) and (
                (AMOUNT_SCOPE.match(prior_text) and re.fullmatch(rf'.{{0,18}}(?:{SHORT_CAP})', text))
                or (FEE_ONLY_SCOPE.fullmatch(prior_text) and CAP_QUOTE_PREFIX.match(text) and CAP.search(text))
                or (_budget_scope_lead(prior_text, text) and CAP.search(text) and _amount(text)
                    and not (_question_after(content, joined[-1]) or _question_after(content, (source, text, start))))
            ):
                source = content[before_start:start + len(source)]
                text, start = _norm(source), before_start
                joined.pop()
            elif (ADJACENT_FEE_CLAUSE.fullmatch(gap) and (SEPARATE_FEE_LEAD.fullmatch(prior_text)
                   or (QUOTE_PRICING_LEAD.fullmatch(prior_text) and PRICING_UNIT.search(prior_text) and not _amount(prior_text)))
                  and FOLLOWING_FEE_LIMIT.match(text) and _amount(text) and not _question_after(content, joined[-1])):
                source, text, start = combined, _norm(combined), before_start
                joined.pop()
            elif POSTING_REFERENCE.match(text) and re.fullmatch(r'\s*[,，]\s*', gap):
                whole = content[before_start:start + len(source)]
                normalized = _norm(whole)
                if _referenced_posting(normalized)[1] and _posting_scope(normalized):
                    source, text, start = whole, normalized, before_start
                    joined.pop()
            elif (ACCESS_SCOPE_START.match(text) and ADJACENT_FEE_CLAUSE.fullmatch(gap)
                  and not _question_after(content, joined[-1])
                  and (_site_access(_norm(combined)) or _document_permission(_norm(combined)))):
                source, text, start = combined, _norm(combined), before_start
                joined.pop()
            elif PERMISSION_LINK.fullmatch(gap):
                whole = content[before_start:start + len(source)]
                normalized = _norm(whole)
                license_use = _license_use(normalized)
                if (FEE_NOT_SEPARATE.fullmatch(normalized) or _document_permission(normalized) or _site_access(normalized)
                        or (license_use and license_use.mode == 'deny' and license_use.asset)):
                    source, text, start = whole, normalized, before_start
                    joined.pop()
        joined.append((source, text, start))
    return joined


def _quoted_rejections(content):
    """Keep the user's own rejection together with the proposal it refers to."""
    masked = QUOTES.sub(lambda match: 'x' * len(match[0]), content)
    quotes = list(QUOTES.finditer(content))
    for index, quote in enumerate(quotes):
        line_start = content.rfind('\n', 0, quote.start()) + 1
        if re.match(r'\s*[>＞]', content[line_start:quote.start()]):
            continue
        boundary = max(masked.rfind(char, line_start, quote.start()) for char in '，,。；;！？!?')
        start = max(line_start, boundary + 1)
        while start < quote.start() and content[start].isspace():
            start += 1
        prefix = content[start:quote.start()]
        reported = bool(REPORTED.search(prefix) or STATED_QUOTE.match(prefix + quote[0]))
        end = quote.end()
        if not (QUOTE_REMOVAL.search(prefix) and not reported and not QUESTION.search(prefix)
                and not NEGATIVE.search(prefix)):
            tail_end = min(quotes[index + 1].start() if index + 1 < len(quotes) else len(content), end + 100)
            end = None
            for segment in re.finditer(r'[^。！？!?；;，,\n]+[？?]?', content[quote.end():tail_end]):
                statement = segment[0].strip()
                if not QUOTE_REMOVAL.search(statement) or REPORTED.search(statement) or QUESTION.search(statement):
                    continue
                gap = content[quote.end():quote.end() + segment.start()]
                separate = any(char in gap for char in '。！？!?；;\n')
                authored = bool(re.match(r'^(?:我(?:們|方)?|本次|這次|今天|現在)', statement))
                if (separate and not TERM_REFERENCE.search(statement)) or (reported and not gap.strip() and not authored):
                    continue
                end = quote.end() + segment.end()
                break
            if end is None:
                continue
        source = content[start:end].rstrip(' \t。；;，,')
        term = _norm(quote[0][1:-1])
        kind = 'commitment' if LOCK.search(term) and _duration(term) is not None else 'terms'
        yield Constraint(kind, 'quoted_term', source, '拒絕引用的條款', term), start


def _contract_terms(text):
    terms = set()
    for match in CONTRACT_TERM.finditer(_comparison_text(text)):
        value = match[0].replace('分成', '抽成').replace('營業額的抽成', '營業額抽成')
        value = re.sub(r'^(每[季月年期]最低)(?:訂購|購買)量$', r'\1採購量', value)
        value = re.sub(r'延誤|逾期', '延遲', value).replace('帳號維護費', '帳戶維護費')
        value = re.sub(r'^單一經銷(?:商|供應)?$', '單一經銷', value).replace('獨家購買', '獨家採購')
        value = re.sub(r'^(檢測結果)(?:日後|事後)?(?:可|得)?轉售$', r'\1轉售', value)
        if '另開商品' in value or value.endswith('販售衍生商品'):
            value = '永久販售衍生商品'
        terms.add(value)
    return terms


def _contract_declined(text, authored):
    if CONTRACT_REMOVAL.search(authored) or CONTRACT_REJECTION_START.search(authored):
        return True
    normalized = _comparison_text(text)
    terms = list(CONTRACT_TERM.finditer(normalized))
    return bool(terms and CONTRACT_REJECTION_END.fullmatch(normalized[terms[-1].end():]))


def _contract_parts(content):
    masked = QUOTES.sub(lambda quote: 'x' * len(quote[0]), content)
    for line in LOGICAL_LINE.finditer(masked):
        if re.match(r'^\s*[>＞]', line[0]):
            continue
        cursor = line.start()
        for edge in [*CLAUSES.finditer(masked, line.start(), line.end()), None]:
            stop = edge.start() if edge else line.end()
            raw = content[cursor:stop]
            text = raw.strip()
            if text:
                start = cursor + len(raw) - len(raw.lstrip())
                yield text, _norm(text), start
            cursor = edge.end() if edge else line.end()


def _license_asset(text):
    if title := NAMED_ACCESS_DOCUMENT.search(text):
        return title['name']
    if LICENSE_OTHER_ASSET.search(text):
        return '其他素材'
    text = re.sub(r'^(?:(?:也|仍)?(?:不得|不能|不可|不准|請勿|不會)(?:再|另)?(?:拿|把|將)?)', '', text)
    match = re.search(LICENSE_ASSET, text)
    if not match:
        return None
    token = _comparison_text(match[0])
    if re.search(r'(?:演示|示範)(?:影片|錄影)$', token):
        return '示範錄影'
    if token.endswith(('試讀音檔', '這批試讀')):
        return '試讀音檔'
    if token.endswith('字稿') and not token.endswith('逐字稿'):
        return '字稿' if re.fullmatch(r'(?:附上|附上了)*(?:的)?字稿', token) else token
    return token.replace('繁體字對照詞表', '繁體對照詞表')


def _literal_license_use(text, question):
    scope = LITERAL_LICENSE_SCOPE.fullmatch(text)
    denial = LITERAL_LICENSE_DENIAL.fullmatch(text)
    deferred = LITERAL_LICENSE_DEFERRAL.fullmatch(text)
    party = None
    if party_denial := LITERAL_PARTY_LICENSE_DENIAL.fullmatch(text):
        asset, party = party_denial['asset'], party_denial['party']
        purpose = party_denial['purpose'] or party_denial['no_right']
        mode = 'deny'
    elif denial:
        asset, purpose = denial['asset'], denial['before'] or denial['after']
        mode = 'deny' if denial['denial'] == '不得' else 'excluded'
    elif scope:
        asset, purpose = scope['asset'], scope['purpose']
        mode = 'grant' if scope['mode'] in {'可', '可以'} else 'only'
    elif deferred:
        asset, purpose, mode = None, deferred['purpose'], 'defer'
    else:
        return None
    if '引文' in purpose:
        return None
    purpose = re.sub(r'(接|承作)別(?=團|組|家|人的)', r'\1其他', purpose)
    purposes = set()
    for part in SCOPE_LIST.split(purpose):
        if not LITERAL_LICENSE_PURPOSE.search(part):
            return None
        normalized = re.sub(r'^(?:拿去)?(?:用(?:於|來|在|作)|放(?:在|進|入)?|作為|在|供|刊(?:在|於)?|投放)(?=.{2,})',
                            '', _comparison_text(part))
        if party:
            normalized = re.sub(r'^自己的(?=商用作品集|招生文宣)|^(?:拿|用)圖(?=(?:接|承作).{0,20}訂單$)',
                                '', normalized)
        normalized = re.sub(r'^(?:這一期|這期|當期)', '本期', normalized)
        normalized = re.sub(r'^製作(?=.{0,25}(?:教材|課程|宣傳|廣告)$)', '', normalized)
        normalized = re.sub(r'使用$|(?<=展示|公告)用$', '', normalized)
        if delivery := next((match for pattern in COURSE_DISTRIBUTION if (match := pattern.fullmatch(normalized))), None):
            audience = re.sub(r'的(?=學員$)', '', delivery['audience'])
            normalized = f"印給{delivery['period']}{audience}"
        purposes.add('literal:' + normalized)
    asset = {'攝影成品': '照片', '現場影像': '影像', '完成的短片': '短片'}.get(asset, asset)
    mixed = mode in {'only', 'grant'} and (NEGATIVE.search(purpose) or re.search(r'不含|不包括|不涵蓋', purpose))
    return LicenseUse(mode, frozenset(purposes), asset,
                      tentative=question or bool(mixed or QUESTION.search(text) or HEDGED.search(text)),
                      party=party)


def _license_use(text, question=False, *, prefer_literal=False):
    text = QUOTES.sub('引文', text).removesuffix('嗎')
    scope_text = DISCLOSURE_REDRAFT.sub('', text)
    scope = LICENSE_SCOPE.fullmatch(scope_text)
    asset_scope = LICENSE_ASSET_SCOPE.fullmatch(scope_text)
    fallback = _literal_license_use(scope_text, question) if not (scope or asset_scope) else None
    if fallback and (prefer_literal or fallback.mode in {'only', 'grant'}):
        return fallback
    if scope or asset_scope:
        fields = (scope or asset_scope).groupdict()
        verb = fields.get('operator', '')
        mode = 'only' if not scope or verb.startswith(('只', '僅', '限')) or fields['authority'].startswith('合作') else 'grant'
        wording = fields['purpose']
        asset = _license_asset(fields.get('asset') or fields.get('role_asset') or '')
    else:
        if not (LICENSE_BEHAVIOR.search(scope_text) or LICENSE_DEFER.search(scope_text)):
            return fallback
        if NEGATIVE.search(scope_text):
            mode = 'deny'
        elif LICENSE_DEFER.search(scope_text):
            mode = 'defer'
        elif LICENSE_EXPLICIT_GRANT.search(scope_text) or QUESTION.search(text):
            mode = 'grant'
        else:
            return fallback
        wording = scope_text
        if mode == 'deny':
            asset_text = re.split(r'(?:留(?:做|作)|剪(?:進|入|成)|製作|用於|用作|發售|轉售)', scope_text, maxsplit=1)[0]
        else:
            asset_text = re.split(r'(?:也歡迎|歡迎|可否|將|會|可(?:以)?|轉貼|剪進|用於|拿來|收進)', scope_text, maxsplit=1)[0]
        asset = _license_asset(asset_text)
    purposes = set()
    for purpose, pattern in LICENSE_PURPOSES:
        if match := pattern.search(wording):
            if edition := match.groupdict().get('edition'):
                purpose += ':' + edition.replace('折頁', '摺頁')
            purposes.add(purpose)
    if not purposes:
        return fallback
    mixed_stance = len(purposes) > 1 and (NEGATIVE.search(wording) or re.search(r'不含|不包括|排除', wording))
    number = LICENSE_OCCURRENCES.search(wording) if purposes == {'newsletter'} else None
    return LicenseUse(mode, frozenset(purposes), asset, int(_chinese_number(number['count'])) if number else None,
                      question or bool(mixed_stance or QUESTION.search(text) or HEDGED.search(text)))


def _placement_asset(text):
    if PLACEMENT_PHOTO.search(text):
        if title := NAMED_ACCESS_DOCUMENT.search(text):
            return '照片:' + _comparison_text(title['name'])
        photo = PLACEMENT_PHOTO_OBJECT.search(text) or PLACEMENT_PHOTO_SUBJECT.match(text)
        if not photo:
            return None
        label = re.sub(r'^(?:本場|當天|當日|當場|本次|這次|本批)+', '', _comparison_text(photo['label']))
        if label in {'', '這些', '那張', '這張', '該張', '這批'}:
            return None
        if label == '活動' and (subject := PLACEMENT_DISPLAY_SUBJECT.search(text)):
            label = _comparison_text(subject['label'])
        return '照片:' + label
    if label := PLACEMENT_NAME_OBJECT.search(text) or PLACEMENT_NAME_SUBJECT.match(text):
        name = _comparison_text(label['label'])
        return label['kind'] + (':' + name if name else '')
    if logo := PLACEMENT_LOGO.search(text):
        return logo[0]
    if PLACEMENT_OTHER_PERFORMANCE.search(text):
        return '其他素材'
    return next((name for name, pattern in PLACEMENT_ASSETS if pattern.search(text)), None)


def _placement_license_use(text, question=False):
    text = QUOTES.sub('引文', text).removesuffix('嗎')
    if '引文' in text or LICENSE_OTHER_ASSET.search(text) or PLACEMENT_OTHER_ASSET.search(text):
        return None
    purposes = {f'literal:placement:{name}' for name, pattern in PLACEMENT_PURPOSES if pattern.search(text)}
    if site := PLACEMENT_STOREFRONT_SAMPLE.search(text):
        purposes.add(f"literal:placement:storefront_sample:{site['location']}")
    highlight = PLACEMENT_HIGHLIGHT.search(text)
    if highlight:
        purposes.add('literal:placement:highlight')
    if not purposes:
        return None
    party = None
    if PLACEMENT_MUST_ALLOW.search(text):
        mode = 'grant'
    elif PLACEMENT_EXCLUSION.search(text):
        if party_match := PLACEMENT_RESTRICTED_PARTY.match(text):
            party = party_match['party']
        mode = 'deny' if party else 'excluded'
    elif PLACEMENT_DEFERRAL.search(text):
        mode = 'defer'
    elif PLACEMENT_ONLY.search(text):
        mode = 'only'
    elif PLACEMENT_GRANT.search(text):
        mode = 'grant'
    else:
        return None
    if mode in {'grant', 'only'} and (role := PLACEMENT_ROLE.match(text)):
        party = role['party']
    seconds = highlight['seconds'] if highlight else None
    uniform_count = seconds and (seconds.isdecimal() or not any(char.isdecimal() for char in seconds))
    cap = int(_chinese_number(seconds)) if uniform_count else None
    if seconds and cap is None and (mixed := PLACEMENT_MIXED_DURATION.fullmatch(seconds)):
        cap = int(_chinese_number(mixed['digits'])) * {'十': 10, '百': 100}[mixed['unit']]
    site = PLACEMENT_NAMED_STORE.search(text) if 'literal:placement:in_store_display' in purposes else None
    sale = PLACEMENT_TRANSACTION.search(text) if 'literal:placement:transaction_agents' in purposes else None
    transaction = '本次' if sale and sale['transaction'] in {'本次', '這次'} else sale['transaction'] if sale else None
    end = PLACEMENT_END.search(text)
    term = end['end'] if end else '永久' if '永久' in text else None
    tentative = (question or QUESTION.search(text) or PLACEMENT_HYPOTHETICAL.match(text)
                 or (highlight and cap is None) or (mode != 'defer' and HEDGED.search(text)))
    return LicenseUse(mode, frozenset(purposes), _placement_asset(text), cap, bool(tentative), party, placement=True,
                      location=site['site'] if site else None, valid_until=term, transaction=transaction)


def _paired_license_exclusion(permission, proposed, text):
    return (proposed and proposed.mode in {'deny', 'defer', 'excluded'} and not proposed.tentative
            and (permission.mode != 'grant' or proposed.mode != 'defer')
            and not proposed.purposes & permission.purposes
            and (not permission.asset or not proposed.asset or proposed.asset == permission.asset)
            and (not permission.placement or proposed.asset or PLACEMENT_PAIR_REFERENCE.search(text)
                 or (permission.asset == '試香組' and proposed.purposes <= PLACEMENT_STOREFRONT_EXCLUSIONS)))


def _license_rules(content, sections):
    facts = [_license_use(part[1], _question_after(content, part))
             or _placement_license_use(part[1], _question_after(content, part)) for part in sections]
    rules, consumed = {}, set()
    for index, (section, fact) in enumerate(zip(sections, facts)):
        if not fact or fact.mode not in {'only', 'deny', 'grant'} or index in consumed:
            continue
        bounded_grant = fact.mode == 'grant' and fact.literal and fact.asset
        if (fact.mode == 'deny' and not fact.asset) or (fact.mode == 'grant' and not bounded_grant):
            continue
        if fact.placement and not fact.asset:
            continue
        if fact.tentative:
            if not bounded_grant:
                consumed.add(index)
            continue
        source, _, start = section
        end = start + len(source)
        companion = None
        if (fact.mode == 'only' or bounded_grant) and index + 1 < len(facts):
            next_section = sections[index + 1]
            other, other_text, other_start = next_section
            candidate = facts[index + 1]
            if fact.placement:
                candidate = _placement_license_use(other_text, _question_after(content, next_section))
            elif fact.literal:
                candidate = _license_use(other_text, _question_after(content, next_section), prefer_literal=True)
            link = PLACEMENT_PAIR_LINK if fact.placement else VERSION_PERMISSION_LINK
            if link.fullmatch(content[end:other_start]) and _paired_license_exclusion(fact, candidate, other_text):
                companion = candidate
                end = other_start + len(other)
                consumed.add(index + 1)
        if (bounded_grant or fact.placement) and companion is None:
            continue
        consumed.add(index)
        rule = Constraint('terms', 'commercial_license', content[start:end], '商業授權的用途與限制', (fact, companion))
        rules[index] = (rule, start)
    return rules, consumed


def _license_status(value, sections, draft):
    required, companion = value
    allowed, restricted, unclear = False, companion is None, False
    governing_asset = required.asset or (companion.asset if companion else None)
    previous = None
    for part in sections:
        if required.placement:
            actual = _placement_license_use(part[1], _question_after(draft, part))
            if (actual and not actual.asset and previous and PLACEMENT_REFERENCE.match(part[1])
                    and RETENTION_LINK.fullmatch(draft[previous[2] + len(previous[0]):part[2]])):
                actual = replace(actual, asset=governing_asset)
            previous = part if actual and actual.asset == governing_asset else None
        else:
            actual = _license_use(part[1], _question_after(draft, part), prefer_literal=required.literal)
        if not actual or actual.asset == '其他素材':
            continue
        if governing_asset and actual.asset and actual.asset != governing_asset:
            continue
        if actual.tentative:
            unclear = True
            continue
        if actual.mode in {'only', 'grant'}:
            if required.placement and actual.purposes & required.purposes:
                qualifiers = ((required.party, actual.party), (required.location, actual.location),
                              (required.valid_until, actual.valid_until), (required.transaction, actual.transaction))
                if any(expected and proposed and expected != proposed for expected, proposed in qualifiers):
                    return 'conflict'
                mandatory = qualifiers if required.mode == 'only' else qualifiers[1:]
                if not actual.asset or any(expected and not proposed for expected, proposed in mandatory):
                    unclear = True
                    continue
            if required.mode == 'deny':
                if (actual.purposes & required.purposes and actual.asset == required.asset
                        and (not required.party or not actual.party or actual.party == required.party)):
                    return 'conflict'
                continue
            if required.mode == 'grant' and companion:
                if (actual.purposes & companion.purposes and actual.asset == governing_asset
                        and (not required.placement or not companion.party or not actual.party or actual.party == companion.party)):
                    return 'conflict'
                if not actual.purposes & required.purposes:
                    continue
                if required.placement and required.cap is not None and actual.cap is not None and actual.cap > required.cap:
                    return 'conflict'
            elif (actual.purposes - required.purposes
                    or (required.cap is not None and actual.cap is not None and actual.cap > required.cap)):
                return 'conflict'
            confirmed = (required.purposes <= actual.purposes and (actual.cap is not None or required.cap is None)
                         and (actual.mode == 'only' or companion is not None))
            allowed |= confirmed
            unclear |= not confirmed
        elif required.mode == 'deny' and required.purposes <= actual.purposes and actual.asset == required.asset:
            allowed |= actual.mode == 'deny' and (not actual.party or actual.party == required.party)
            unclear |= not allowed
        elif actual.purposes & required.purposes and actual.mode in {'deny', 'excluded'}:
            return 'conflict'
        elif companion and companion.purposes <= actual.purposes:
            if not actual.party or actual.party == companion.party:
                restricted |= (actual.mode == companion.mode
                               or (companion.mode == 'excluded' and actual.mode in {'deny', 'defer'}))
            unclear |= not restricted
    if unclear or (companion and allowed != restricted):
        return 'uncertain'
    return 'preserved' if allowed and restricted else 'missing'


def _record_deadline(text):
    event, days, action = RETIRE_RECORD_EVENT.search(text), RETIRE_RECORD_DAYS.search(text), RETIRE_RECORD_ACTION.search(text)
    if not event or not days or not action or not (event.end() <= days.start() or days.end() <= event.start()):
        return None
    asset = RETIRE_RECORD_DOCUMENT.search(text)
    calendar = '工作日' if days['unit'] == '工作日' else '曆日'
    return event['event'] + ':' + calendar, int(_chinese_number(days['days'])), asset[0] if asset else None, action[0]


def _trade_cancellation(text):
    if TRADE_CANCEL_EVENT.search(text):
        return 'emergency', None
    if checkin := TRADE_CHECKIN_WINDOW.search(text):
        if checkin['later']:
            return None, None
        calendar = 'checkin_workdays' if checkin['unit'] == '工作日' else 'checkin_calendar'
        return calendar, int(_chinese_number(checkin['days']))
    if window := TRADE_CANCEL_WINDOW.search(text):
        return 'workdays', int(_chinese_number(window['days']))
    return None, None


def _cancellation_party(text):
    match = TRADE_CANCEL_PARTY.search(text)
    if not match:
        return None
    return 'provider' if match['party'] in {'出租方', '供應方', '場館'} else 'requester'


def _trade_failure(text):
    found = [condition for condition, pattern in TRADE_FAILURES if pattern.search(text)]
    return found[0] if len(found) == 1 else None



def _remedy_window(text):
    if period := REMEDY_WINDOW.search(text):
        raw_count = period['count']
        if not raw_count.isdecimal() and any(char.isdecimal() for char in raw_count):
            return None
        count = int(_chinese_number(raw_count))
        origin = {'收到貨': '收貨', '送達': '交貨', '交付': '交貨', '到貨': '交貨'}.get(period['anchor'], period['anchor'])
        unit = period['unit']
        return origin, count * (7 if unit in {'週', '星期'} else 1), '工作日' if unit == '工作日' else '曆日'
    if deadline := REMEDY_DEADLINE.search(text):
        day = deadline['day'].replace('星期', '週').replace('週天', '週日')
        period = {'上午': '早', '早上': '早', '晚間': '晚', '晚上': '晚'}.get(deadline['period'], deadline['period'] or '')
        return 'deadline', day, period
    return _remedy_service_day(text)


def _remedy_service_day(text):
    if re.search(r'當天|同一天|同日', text):
        return 'service', 'same_day', ''
    if re.search(r'隔天|翌日|次日', text):
        return 'service', 'next_day', ''
    return None


def _remedy_windows(trigger, action):
    periods = (_remedy_window(trigger), _remedy_window(action), _remedy_service_day(action))
    return tuple(dict.fromkeys(period for period in periods if period is not None))


def _remedy_item(text):
    name = re.sub(r'^(?:裝訂好(?:的)?|印好(?:的)?|收到的|到貨的|有)', '', text)
    name = REMEDY_EVENT_NEGATION.sub('', name)
    name = re.sub(r'(?:若|如果|假如)?(?:是|於|在|有)?$', '', name).strip()
    if name in {'設備', '器材', '機器', '租用設備', '租用器材', '成品', '產品', '替代品'}:
        return ''
    return _comparison_text(name)


def _remedy_role(name):
    if re.fullmatch(REMEDY_SUPPLIER, name):
        return 'supplier'
    if re.fullmatch(REMEDY_CUSTOMER, name):
        return 'buyer'
    if name.startswith('主辦'):
        return 'organizer'
    return name


def _remedy_event(text):
    subject_text = REMEDY_AUTHORED_LEAD.sub('', text)
    subject_text = re.sub(r'^(?:若是|如果|假如|顧客發現|若|如有|如|成品)+', '', subject_text)
    subject_text = re.sub(r'^(?:判定|發現|有)(?=.{2,12}出廠瑕疵)', '', subject_text)
    subject_text = re.sub(r'^.*?內(?:若|如)?(?:判定|發現|出現)(?=.{2,12}出廠瑕疵)', '', subject_text)
    for kind, pattern in REMEDY_EVENTS:
        if match := pattern.search(subject_text):
            subject = _comparison_text(match.groupdict().get('subject') or '')
            prefix = subject_text[:match.start()]
            inverted = False
            if kind in {'ordinary_failure', 'missing_pages'}:
                subject = _remedy_item(prefix)
                inverted = bool(REMEDY_EVENT_NEGATION.search(prefix))
            if kind == 'surface_detachment':
                condition = re.sub(r'(?:發現|出現|發生|看見)\s*$', '', prefix)
                inverted = bool(REMEDY_EVENT_NEGATION.search(condition))
            if kind == 'venue_cancellation':
                subject = 'venue' if subject.startswith(('場地', '場館')) else 'organizer'
                inverted = bool(REMEDY_EVENT_NEGATION.search(prefix) or re.search(r'(?:不是|非由|並非)$', prefix))
            if kind == 'rain_cancellation':
                cancellation = REMEDY_CANCEL_TARGET.sub('', text.split('取消', 1)[0])
                party = REMEDY_CANCEL_PARTY.search(cancellation)
                subject = _remedy_role(party[0]) if party else ''
            return kind, subject, inverted
    return None


def _remedy_action_set(text):
    return frozenset(kind for kind, pattern in REMEDY_ACTIONS if pattern.search(text))


def _remedy_fees(text):
    fees = set()
    if re.search(r'免費|無償|不收(?:費|任何費)', text):
        fees.add('free')
    if re.search(r'免(?:收)?工料費|不收(?:取)?工料費|工料費不(?:另收|另計|收取)', text):
        fees.add('materials')
    if re.search(r'免運|不收運費', text) or ('運費' in text and REMEDY_SELLER_PAYS.search(text)):
        fees.add('shipping')
    if '來回運費' in text and REMEDY_SELLER_PAYS.search(text):
        fees.add('round_trip_shipping')
    if REMEDY_CHARGE.search(text) and not re.search(r'(?:不|免)(?:另計|另收|加收)', text):
        fees.add('charge')
    if REMEDY_BUYER_PAYS.search(text):
        fees.add('buyer_shipping')
    if REMEDY_MATERIAL_PAYER.search(text):
        fees.add('buyer_materials')
    return frozenset(fees)


def _remedy_fee_continuation(content, sections, last, end, actions, *, source):
    for index in range(last + 1, min(last + 4, len(sections))):
        raw, text, start = sections[index]
        gap = content[end:start]
        reference = REMEDY_FEE_REFERENCE.match(text)
        fee_text = text[reference.end():] if reference else text
        if TRADE_OTHER_SCOPE.match(text) or _remedy_event(text) or QUOTES.search(text):
            return None
        same_sentence = index == last + 1 and (ADJACENT_FEE_CLAUSE.fullmatch(gap) or gap.strip() in {'但', '不過'})
        if source and not same_sentence:
            return None
        if ('\n\n' in gap or (index == last + 1 and not same_sentence and not REMEDY_FEE_SENTENCE.fullmatch(gap))):
            return None
        fee_action = _remedy_action_set(fee_text)
        deduction = 'refund' in actions and REMEDY_REFUND_DEDUCTION.match(fee_text)
        if ((REMEDY_FEE_CONTINUATION.match(fee_text) or deduction) and (not fee_action or actions & fee_action)
                and (same_sentence or reference or fee_action or index == last + 1)):
            return index, start + len(raw), text
        if fee_action:
            return None
    return None


def _service_remedies(content, sections, *, source=False):
    for index, part in enumerate(sections):
        raw, text, start = part
        outside = QUOTES.sub('引文', text)
        attribution = REMEDY_SOURCE_ATTRIBUTION.match(outside) or TRADE_REPORTED.match(outside)
        if '引文' in outside or (source and attribution):
            continue
        if attribution:
            outside = outside[attribution.end():]
        inline = REMEDY_INLINE.fullmatch(outside)
        trigger = inline['trigger'] if inline and _remedy_action_set(inline['body']) else outside
        event = _remedy_event(trigger)
        if not event:
            continue
        body = inline['body'] if trigger != outside else outside
        end = start + len(raw)
        last = index
        tentative = _question_after(content, part) or bool(attribution or QUESTION.search(outside) or TRADE_UNCERTAIN.search(outside))
        actions = _remedy_action_set(body)
        if not actions and index + 1 < len(sections):
            next_raw, next_text, next_start = sections[index + 1]
            if not ADJACENT_FEE_CLAUSE.fullmatch(content[end:next_start]) or TRADE_OTHER_SCOPE.match(next_text):
                continue
            body = QUOTES.sub('引文', next_text)
            actions = _remedy_action_set(body)
            if '引文' in body or _remedy_event(body) or not actions:
                continue
            last = index + 1
            end = next_start + len(next_raw)
            tentative |= _question_after(content, sections[last]) or bool(QUESTION.search(body) or TRADE_UNCERTAIN.search(body))
        tentative |= bool(REMEDY_PROPOSED_BY_OTHER.search(body) or TRADE_REPORTED.search(body))
        requirement = outside if inline and trigger != outside else body
        if not actions or (source and (tentative or not REMEDY_REQUEST.search(requirement))):
            continue
        windows = _remedy_windows(trigger, body)
        if fee := _remedy_fee_continuation(content, sections, last, end, actions, source=source):
            last, end, fee_text = fee
            body += ',' + fee_text
            tentative |= _question_after(content, sections[last]) or bool(QUESTION.search(fee_text) or TRADE_UNCERTAIN.search(fee_text))
        payer = 'supplier' if REMEDY_PARTY.search(body) else 'buyer' if REMEDY_BUYER_PAYS.search(body) else None
        money = REMEDY_MONEY.search(body) if 'refund' in actions or 'credit' in actions else None
        recipient, replacement = None, None
        if 'refund' in actions:
            if party := REMEDY_REFUND_PAYER.search(body):
                payer = _remedy_role(party['party'])
            if party := REMEDY_REFUND_RECIPIENT.search(body):
                recipient = _remedy_role(party['party'])
        if 'exchange' in actions and (asset := REMEDY_REPLACEMENT.search(body)):
            replacement = _remedy_item(asset['asset']) or None
        scope = frozenset(name for name, pattern in (
            ('entire_package', r'整包|全包(?:換|更換)'), ('same_grade', r'同等級|相同等級'),
            ('full_refund', r'全額|全數退|全部退|退(?:還|回)當次租金'),
            ('single_piece', r'只(?:換|更換)(?:那|這|一)?(?:一)?片'), ('partial_refund', r'只退|部分退|退一半|退半額'),
        ) if re.search(pattern, body))
        if 'credit' in actions and REMEDY_NEXT_SESSION_CREDIT.search(body):
            scope |= {'next_session_credit'}
        if 'refund' in actions and any(REMEDY_REFUND_DEDUCTION.match(part) for part in body.split(',')):
            scope |= {'partial_refund'}
        terms = Remedy(event=event[0], subject=event[1], actions=actions, windows=windows, scope=scope, fees=_remedy_fees(body),
                       payer=payer, refund_item=money[0] if money else None, recipient=recipient, replacement=replacement,
                       inverted=event[2], tentative=tentative, refused=bool(REMEDY_REFUSAL.search(body)))
        if not source or not (terms.refused or terms.inverted):
            yield index, last, start, end, terms


def _remedy_status(required, sections, draft):
    states = []
    for *_, actual in _service_remedies(draft, sections):
        if actual.event != required.event:
            continue
        if required.subject and actual.subject and actual.subject != required.subject:
            if actual.event in {'rain_cancellation', 'venue_cancellation'}:
                states.append('conflict')
            continue
        required_replacement = required.replacement or (required.subject if required.event == 'ordinary_failure' else None)
        required_windows = set(required.windows)
        actual_windows = set(actual.windows)
        refund_payer = required.payer if 'refund' in required.actions else None
        missing_details = (required.subject and not actual.subject or not required_windows <= actual_windows
                           or any(a and not b for a, b in ((required.refund_item, actual.refund_item), (required.recipient, actual.recipient),
                                                           (refund_payer, actual.payer))))
        if actual.tentative:
            states.append('uncertain')
            continue
        if (actual.refused or actual.inverted or not actual.actions & required.actions
                or ('refund' in required.actions and 'credit' in actual.actions)
                or (required_windows - actual_windows and actual_windows - required_windows)
                or (required.refund_item and actual.refund_item and required.refund_item != actual.refund_item)
                or (required.payer and actual.payer and required.payer != actual.payer)
                or (required.recipient and actual.recipient and required.recipient != actual.recipient)
                or (required_replacement and actual.replacement and required_replacement != actual.replacement)
                or (required.fees and actual.fees & {'charge', 'buyer_shipping'})
                or (required.fees & {'free', 'materials'} and 'buyer_materials' in actual.fees)
                or ('entire_package' in required.scope and 'single_piece' in actual.scope)
                or ('full_refund' in required.scope and 'partial_refund' in actual.scope)):
            return 'conflict'
        fees = actual.fees | ({'materials', 'shipping'} if 'free' in actual.fees else set())
        if required.actions <= actual.actions and required.scope <= actual.scope and required.fees <= fees and not missing_details:
            states.append('preserved')
        else:
            states.append('uncertain')
    return _result(states)


def _renewal_cycle(text):
    cycle = TRADE_RENEW_CYCLE.search(text)
    return cycle['cycle'] if cycle else None


def _denies_automatic_renewal(text, automatic):
    before, after = text[:automatic.start()], text[automatic.end():]
    if (DOUBLE_NEGATION.search(text) or TRADE_AUTO_RENEW_NOT_DISABLED.search(before)
            or TRADE_AUTO_RENEW_BAN_NOUN.search(after)):
        return False
    denial = _prohibition(text)
    return bool((denial and TRADE_AUTO_RENEW.search(denial.target)) or TRADE_AUTO_RENEW_DISABLED.search(before)
                or TRADE_AUTO_RENEW_DISABLED_AFTER.fullmatch(after))


def _denies_fixed_package(text, fixed):
    prefix = text[:fixed.start()]
    return not (DOUBLE_NEGATION.search(text) or TRADE_FIXED_PACKAGE_RETAINED.search(prefix)) and bool(
        TRADE_FIXED_PACKAGE_DENIAL.search(prefix) or TRADE_FIXED_PACKAGE_EXCLUDED.fullmatch(text[fixed.end():])
    )


def _denies_rent_difference(text, difference):
    return not DOUBLE_NEGATION.search(text) and bool(TRADE_RENT_DIFFERENCE_DENIAL.search(text[:difference.start()]))


def _substitution_term(content, sections, index):
    raw, text, start = sections[index]
    text = QUOTES.sub('引文', text)
    variant = TRADE_SUBSTITUTION.search(text)
    if (not variant or TRADE_SUBSTITUTION_NEGATED.search(text[:variant.start()])
            or TRADE_OTHER_SCOPE.search(text) or REMEDY_SOURCE_ATTRIBUTION.match(text)
            or _question_after(content, sections[index]) or HISTORICAL.search(text)):
        return None
    options = [(index, text[variant.end():])]
    if index + 1 < len(sections):
        following = sections[index + 1]
        if ADJACENT_FEE_CLAUSE.fullmatch(content[start + len(raw):following[2]]):
            options.append((index + 1, QUOTES.sub('引文', following[1])))
    for last, policy in options:
        phase = TRADE_SUBSTITUTION_PHASE.search(policy)
        option = TRADE_SUBSTITUTION_OPTION.search(policy)
        assertion = re.sub(r'選擇是否(?=退掉|退回|取消|不買|不收)', '選擇', policy)
        if (not (phase and phase['when'] == '前' and option and TRADE_BUYER_CHOICE.search(policy)
                 and TRADE_SUBSTITUTION_REQUIRED.search(policy))
                or TRADE_OTHER_SCOPE.search(policy) or REMEDY_SOURCE_ATTRIBUTION.match(policy)
                or _question_after(content, sections[last]) or HEDGED.search(assertion) or _prohibition(policy)):
            continue
        final_raw, _, final_position = sections[last]
        source = content[start:final_position + len(final_raw)]
        return TradeTerm('substitution', variant['attribute'], before=phase['phase'], unit=option['unit']), source, last


def _delivery_receipt_step(content, sections, index):
    raw, text, start = sections[index]
    if QUOTES.search(text) or TRADE_OTHER_SCOPE.match(text) or REMEDY_SOURCE_ATTRIBUTION.match(text):
        return None
    if not (arrival := SIGNED_DELIVERY_DESTINATION.search(text)):
        return None
    recipient = _comparison_text(arrival['recipient']).replace('櫃台', '櫃檯').replace('櫃臺', '櫃檯')
    tail = text[arrival.end():].strip().removesuffix('嗎')
    last = index
    if not tail and index + 1 < len(sections):
        following = sections[index + 1]
        if ADJACENT_FEE_CLAUSE.fullmatch(content[start + len(raw):following[2]]):
            continuation = following[1].removesuffix('嗎')
            if DELIVERY_SIGNATURE.fullmatch(continuation) or DELIVERY_NO_SIGNATURE.fullmatch(continuation):
                tail, last = continuation, index + 1
    if DELIVERY_SIGNATURE.fullmatch(tail):
        signature = 'required'
    elif DELIVERY_NO_SIGNATURE.fullmatch(tail):
        signature = 'waived'
    else:
        signature = 'unspecified'
    tentative = any(_question_after(content, part) or HEDGED.search(part[1]) for part in sections[index:last + 1])
    return recipient, signature, tentative, last


def _delivery_dropoff(text):
    if QUOTES.search(text) or TRADE_OTHER_SCOPE.match(text) or REMEDY_SOURCE_ATTRIBUTION.match(text):
        return None
    if not (placement := DELIVERY_DROP.search(text)):
        return None
    prefix, tail = text[:placement.start()], text[placement.end():].removesuffix('嗎')
    if DELIVERY_DROP_DENIAL.search(prefix) or DELIVERY_DROP_INVALID.fullmatch(tail):
        return _comparison_text(placement['place']), 'rejected'
    if ALLOW.search(prefix) or re.search(r'(?:可|會|將|就|先)(?:直接)?$', prefix) or DELIVERY_DROP_ACCEPTED.fullmatch(tail):
        return _comparison_text(placement['place']), 'allowed'
    return None


def _required_delivery_receipt(content, sections, index):
    _, text, start = sections[index]
    if (not re.search(r'必須|務必|須|需(?!求)|得|要|應|只可|只能', text)
            or HISTORICAL.match(text) or PAST_ROUTINE.match(text) or TRADE_REPORTED.match(text)):
        return None
    step = _delivery_receipt_step(content, sections, index)
    if not step or step[1] != 'required' or step[2]:
        return None
    recipient, _, _, last = step
    excluded = None
    raw, _, position = sections[last]
    if last + 1 < len(sections):
        following = sections[last + 1]
        gap = content[position + len(raw):following[2]]
        if (ADJACENT_FEE_CLAUSE.fullmatch(gap) and not _question_after(content, following)
                and not HEDGED.search(following[1]) and (drop := _delivery_dropoff(following[1])) and drop[1] == 'rejected'):
            excluded = drop[0]
            last += 1
            raw, _, position = following
    return DeliveryReceipt(recipient, excluded), content[start:position + len(raw)], last


def _delivery_receipt_status(receipt, sections, draft):
    signed, partial = False, False
    dropoff_rejected = receipt.excluded_dropoff is None
    for index, part in enumerate(sections):
        if step := _delivery_receipt_step(draft, sections, index):
            partial = True
            recipient, signature, tentative, _ = step
            if recipient == receipt.recipient and not tentative:
                if signature == 'waived':
                    return 'conflict'
                signed |= signature == 'required'
        drop = _delivery_dropoff(part[1])
        if not drop or drop[0] != receipt.excluded_dropoff:
            continue
        partial = True
        if _question_after(draft, part) or QUESTION.search(part[1]):
            continue
        if drop[1] == 'allowed':
            return 'conflict'
        if not HEDGED.search(part[1]):
            dropoff_rejected = True
    if signed and dropoff_rejected:
        return 'preserved'
    return 'uncertain' if partial else 'missing'


def _trade_following_clause(content, sections, index):
    if index + 1 >= len(sections):
        return None
    raw, _, start = sections[index]
    following = sections[index + 1]
    if (ADJACENT_FEE_CLAUSE.fullmatch(content[start + len(raw):following[2]])
            and not (_question_after(content, following) or HEDGED.search(following[1])
                     or QUOTES.search(following[1]) or TRADE_OTHER_SCOPE.match(following[1]))):
        return following
    return None


def _denies_box_loss(text):
    denial = _prohibition(text)
    return bool(denial and BOX_LOSS_BASIS.search(denial.target))


def _inspection_signoff_status(term, sections, draft):
    checked, partial, box_excluded = False, False, False
    for part in sections:
        text = part[1]
        if QUOTES.search(text) or TRADE_OTHER_SCOPE.match(text) or REMEDY_SOURCE_ATTRIBUTION.match(text):
            continue
        tentative = _question_after(draft, part) or HEDGED.search(text)
        if (reverse := SIGNOFF_BEFORE_INSPECTION.search(text)) and _comparison_text(reverse['goods']) == term.goods:
            if not tentative and not _prohibition(text):
                return 'conflict'
            partial = True
        if (inspection := INSPECTION_BEFORE_SIGNOFF.search(text)) and _comparison_text(inspection['goods']) == term.goods:
            partial = True
            onsite = INSPECTION_ONSITE.search(text[:inspection.start()]) or RETURN_TOGETHER.search(text[:inspection.start()])
            checked |= not (tentative or _prohibition(text)) and (not term.onsite or bool(onsite))
        if BOX_LOSS_BASIS.search(text):
            partial = True
            if not tentative:
                if _denies_box_loss(text):
                    box_excluded = True
                elif _explicit_conflict(text):
                    return 'conflict'
    if checked and box_excluded:
        return 'preserved'
    return 'uncertain' if partial else 'missing'


def _consent_for_change(text):
    for form in CONSENT_BEFORE_CHANGE:
        if match := form.search(text):
            party = _comparison_text(match['approver']).removesuffix('的')
            party = '我方' if party in {'我', '我們', '我方', '本方'} else party
            item = '車型' if match['item'] == '車輛型號' else match['item']
            return ChangeConsent(item, party, match['form'] == '書面')
    return None


def _change_consent_status(term, sections, draft):
    states = []
    for part in sections:
        text = part[1]
        if QUOTES.search(text) or TRADE_OTHER_SCOPE.match(text) or REMEDY_SOURCE_ATTRIBUTION.match(text):
            continue
        tentative = _question_after(draft, part) or HEDGED.search(text)
        affirmative = not (tentative or _prohibition(text))
        if (approved := _consent_for_change(text)) and approved.item == term.item:
            if affirmative and NOTIFY_ONLY_ALTERNATIVE.search(text):
                return 'conflict'
            same_approval = approved.approver == term.approver and (approved.written or not term.written)
            states.append('preserved' if same_approval and affirmative else 'uncertain')
            continue
        changed = re.search(CONTRACT_CHANGE, text)
        if not changed or changed['item'] not in {term.item, '車輛型號' if term.item == '車型' else term.item}:
            continue
        if affirmative and (NOTIFY_ONLY_ALLOWED.search(text) or _explicit_conflict(text)):
            return 'conflict'
        states.append('uncertain')
    return _result(states)


def _delivery_clock_minutes(value):
    period = DELIVERY_WINDOW_PERIOD.match(value)
    if period:
        value = value[period.end():]
    if ':' in value:
        h, m = value.split(':')
        hour, minute = int(h), int(m)
    else:
        h, m = value.split('點')
        def number(raw):
            if not raw.isdecimal() and any(char.isdecimal() for char in raw):
                return None
            return int(_chinese_number(raw)) if raw else 0
        hour, minute = number(h), 30 if m == '半' else number(m.removesuffix('分'))
        if hour is None or minute is None:
            return None
    if not (0 <= hour < 24 and 0 <= minute < 60):
        return None
    if period and period[0] in {'下午', '晚間', '晚上'} and hour < 12:
        hour += 12
    return hour * 60 + minute


def _delivery_window_clocks(text):
    for clock in DELIVERY_CLOCK_RANGE.finditer(text):
        opening = _delivery_clock_minutes(clock['start'])
        closing = _delivery_clock_minutes(clock['end'])
        if opening is not None and closing is not None and opening < closing:
            yield opening, closing


def _delivery_window_activity(text):
    if DELIVERY_WINDOW_MEALS.search(text):
        return 'meal'
    return 'goods' if DELIVERY_WINDOW_GOODS.search(text) else None


def _related_delivery_window(content, sections, index):
    raw, text, start = sections[index]
    if not _operative_term(text) or DELIVERY_WINDOW_OTHER_BATCH.match(text):
        return None
    last, end = index, start + len(raw)
    if index + 1 < len(sections):
        following, tail, offset = sections[index + 1]
        if (SERVICE_CAVEAT_LINK.fullmatch(content[end:offset]) and _operative_term(tail)
                and not DELIVERY_WINDOW_OTHER_BATCH.match(tail)
                and (DELIVERY_GUARD_OUTSIDE.search(tail)
                     or re.search(DELIVERY_WINDOW_EMPTY_DESK, tail))):
            last, end = index + 1, offset + len(following)
            if re.fullmatch(DELIVERY_WINDOW_EMPTY_DESK, tail) and last + 1 < len(sections):
                extra_raw, extra, extra_start = sections[last + 1]
                if (DELIVERY_WINDOW_EMPTY_LINK.fullmatch(content[end:extra_start])
                        and DELIVERY_WINDOW_LEAVE.match(extra) and _operative_term(extra)):
                    last, end = last + 1, extra_start + len(extra_raw)
            text = _norm(content[start:end])
    tentative = any(_question_after(content, part) or QUESTION.search(part[1]) or TRADE_UNCERTAIN.search(part[1])
                    for part in sections[index:last + 1])
    return text, content[start:end], last, tentative


def _required_delivery_window(content, sections, index):
    text = sections[index][1]
    if (not (scope := DELIVERY_WINDOW_TERM.match(text)) or not DELIVERY_WINDOW_EDIT.search(text)
            or HEDGED.search(text) or USER_INQUIRY.search(text)):
        return None
    if not (parts := _related_delivery_window(content, sections, index)):
        return None
    joined, source, last, tentative = parts
    if tentative:
        return None
    clocks = tuple(_delivery_window_clocks(joined))
    if len(clocks) > 1:
        return None
    clock = clocks[0] if clocks else None
    days = 'weekdays' if DELIVERY_WINDOW_WEEKDAY.search(joined) else 'weekend' if DELIVERY_WINDOW_WEEKEND.search(joined) else None
    period = DELIVERY_WINDOW_PERIOD.search(text)
    staffed = bool(DELIVERY_WINDOW_STAFFED.search(joined))
    guard_refusal = bool(DELIVERY_GUARD_OUTSIDE.search(joined) and DELIVERY_GUARD_NO_RECEIPT.search(joined))
    if not (clock or (days and period and staffed)):
        return None
    activity = 'meal' if scope['activity'] == '送餐' else 'goods'
    window = DeliveryWindow(activity, clock, days,
                            DELIVERY_WINDOW_PERIOD_ALIAS.get(period[0], period[0]) if period and not clock else None,
                            staffed, guard_refusal)
    return window, source, last


def _delivery_window_status(expected, sections, draft):
    states = []
    for index, (_, raw_text, _) in enumerate(sections):
        if _delivery_window_activity(raw_text) != expected.activity:
            continue
        if not (parts := _related_delivery_window(draft, sections, index)):
            continue
        text, _, _, tentative = parts
        if tentative:
            states.append('uncertain')
            continue
        period = DELIVERY_WINDOW_PERIOD.search(text)
        period_name = DELIVERY_WINDOW_PERIOD_ALIAS.get(period[0], period[0]) if period else None
        days = 'weekdays' if DELIVERY_WINDOW_WEEKDAY.search(text) else 'weekend' if DELIVERY_WINDOW_WEEKEND.search(text) else None
        clocks = tuple(_delivery_window_clocks(text))
        outside = bool(DELIVERY_GUARD_OUTSIDE.search(text))
        if (expected.days and days and expected.days != days
                or expected.days == 'weekdays' and DELIVERY_WINDOW_ALTERNATE_WEEKEND.search(text)
                or expected.period and period_name and expected.period != period_name
                or expected.staffed_desk and DELIVERY_WINDOW_UNSTAFFED.search(text)
                     and not DELIVERY_WINDOW_UNSTAFFED_DENIAL.search(text)
                or expected.guard_refuses_outside and outside and DELIVERY_GUARD_MAY_RECEIVE.search(text)
                or expected.minutes and any(opening < expected.minutes[0] or closing > expected.minutes[1]
                                            for opening, closing in clocks)):
            return 'conflict'
        preserved = ((not expected.days or days == expected.days)
                     and (not expected.period or period_name == expected.period)
                     and (not expected.staffed_desk or DELIVERY_WINDOW_STAFFED.search(text))
                     and (not expected.minutes or clocks)
                     and (not expected.guard_refuses_outside or (outside and DELIVERY_GUARD_NO_RECEIPT.search(text))))
        states.append('preserved' if preserved else 'uncertain')
    return _result(states)


def _operative_term(text):
    return not (QUOTES.search(text) or HISTORICAL.match(text) or PAST_ROUTINE.match(text)
                or TRADE_OTHER_SCOPE.match(text) or RETURN_DIFFERENT_SCOPE.match(text)
                or REMEDY_SOURCE_ATTRIBUTION.match(text) or RETURN_COMPLETION_ATTRIBUTION.match(text) or REPORTED.search(text))


def _return_completion_basis(text):
    if not (RETURN_COMPLETION_TOPIC.search(text) and RETURN_COMPLETION_DECISION.search(text)):
        return None
    driver = RETURN_DRIVER_SCAN.search(text)
    warehouse = RETURN_WAREHOUSE_ENTRY.search(text) and not RETURN_EVIDENCE_DENIAL.search(text)
    if warehouse and (not driver or re.search(r'或|任一|擇一', text)):
        return 'warehouse_entry'
    if driver:
        return 'driver_scan'
    return None


def _required_return_completion(content, sections, index):
    raw, text, start = sections[index]
    if (not _operative_term(text) or _question_after(content, sections[index])
            or HEDGED.search(text) or USER_INQUIRY.search(text) or _prohibition(text)):
        return None
    if _return_completion_basis(text) != 'driver_scan':
        return None
    following = _trade_following_clause(content, sections, index)
    if following and RETURN_REJECT_WAREHOUSE.fullmatch(following[1]):
        ending, _, offset = following
        return content[start:offset + len(ending)], index + 1
    return raw, index


def _return_completion_status(sections, draft):
    states = []
    for part in sections:
        _, text, _ = part
        if not (_operative_term(text) and RETURN_COMPLETION_TOPIC.search(text)
                and (RETURN_DRIVER_SCAN.search(text) or RETURN_WAREHOUSE_ENTRY.search(text))):
            continue
        if _question_after(draft, part) or QUESTION.search(text) or TRADE_UNCERTAIN.search(text):
            states.append('uncertain')
            continue
        basis = _return_completion_basis(text)
        if basis == 'warehouse_entry' or (basis == 'driver_scan' and _prohibition(text)):
            return 'conflict'
        states.append('preserved' if basis == 'driver_scan' else 'uncertain')
    return _result(states)


def _contract_payment_parts(content, sections, index):
    raw, text, start = sections[index]
    first, final = CONTRACT_FIRST_PAYMENT.search(text), CONTRACT_FINAL_PAYMENT.search(text)
    if bool(first) == bool(final) or not _operative_term(text):
        return None
    last, end = index, start + len(raw)
    following = _trade_following_clause(content, sections, index)
    if (following and not (CONTRACT_FIRST_PAYMENT.search(following[1]) or CONTRACT_FINAL_PAYMENT.search(following[1]))
            and _operative_term(following[1]) and (CONTRACT_PAYMENT_AFTER.search(following[1])
                 or CONTRACT_PAYMENT_AUTHORIZATION.search(following[1])
                 or CONTRACT_PAYMENT_EARLY.search(text + ',' + following[1]))):
        raw, second, pos = following
        text += ',' + second
        last, end = index + 1, pos + len(raw)
    days = CONTRACT_INSPECTION_LIMIT.search(text)
    share = CONTRACT_PAYMENT_HOLD.search(text)
    percent = None if share is None else (
        int(share['pct']) if share['pct'] is not None else int(_chinese_number(share['tens'])) * 10)
    checks = frozenset(name for name, pattern in CONTRACT_PAYMENT_CHECKS if pattern.search(text))
    term = PaymentCheckpoint('first' if first else 'final', checks,
                             int(_chinese_number(days['days'])) if days else None, percent)
    tentative = any(_question_after(content, part) or USER_INQUIRY.search(part[1])
                    or QUESTION.search(part[1]) or TRADE_UNCERTAIN.search(part[1])
                    for part in sections[index:last + 1])
    return term, text, content[start:end], last, tentative


def _required_payment_checkpoint(content, sections, index):
    if not (parts := _contract_payment_parts(content, sections, index)):
        return None
    term, text, source, last, tentative = parts
    if (tentative or not (CONTRACT_PAYMENT_LEAD.search(text) and CONTRACT_PAYMENT_EDIT.search(text))
            or not CONTRACT_PAYMENT_AFTER.search(text) or CONTRACT_PAYMENT_EARLY.search(text) or not term.checks):
        return None
    return term, source, last


def _payment_checkpoint_status(required, sections, draft):
    states = []
    for index in range(len(sections)):
        if not (parts := _contract_payment_parts(draft, sections, index)) or parts[0].stage != required.stage:
            continue
        actual, text, _, _, tentative = parts
        if tentative or CONTRACT_PAYMENT_DISCURSIVE.search(text):
            states.append('uncertain')
            continue
        limited = CONTRACT_PAYMENT_LIMITED_GATE.search(text)
        after_check = CONTRACT_PAYMENT_AFTER.search(text) or (limited and CONTRACT_PAYMENT_AUTHORIZATION.search(text))
        if (CONTRACT_PAYMENT_EARLY.search(text)
                or (after_check and limited and not required.checks <= actual.checks)
                or (required.inspection_days is not None and actual.inspection_days is not None
                    and actual.inspection_days > required.inspection_days)
                or (required.retained_percent is not None and actual.retained_percent is not None
                    and actual.retained_percent != required.retained_percent)):
            return 'conflict'
        keeps_deadline = (required.inspection_days is None or
                          (actual.inspection_days is not None and actual.inspection_days <= required.inspection_days))
        keeps_share = required.retained_percent is None or actual.retained_percent == required.retained_percent
        states.append('preserved' if after_check and required.checks <= actual.checks and keeps_deadline and keeps_share else 'uncertain')
    return _result(states)


def _waybill_parts(content, sections, index):
    part = sections[index]
    _, text, _ = part
    if (not WAYBILL_DOCUMENT.search(text) or QUOTES.search(text) or TRADE_OTHER_SCOPE.match(text)
            or HISTORICAL.match(text) or PAST_ROUTINE.match(text) or REMEDY_SOURCE_ATTRIBUTION.match(text)):
        return ()
    attached = [part]
    for cursor in range(index, min(index+3, len(sections))):
        next_part = _trade_following_clause(content, sections, cursor)
        if not next_part:
            break
        following = next_part[1]
        if (WAYBILL_DOCUMENT.search(following) or WAYBILL_OTHER_COPY.match(following)
                or not (WAYBILL_SIGN.search(following) or WAYBILL_NO_PAPER.search(following))):
            break
        attached.append(next_part)
    return tuple(attached)


def _paper_waybill_signatures(parts, count):
    all_signed = False
    for _, text, _ in parts:
        if WAYBILL_WAIVED.search(text) or WAYBILL_SIGNING_PROXY.search(text):
            return 'conflict'
        if WAYBILL_OTHER_SIGNER.search(text) and not WAYBILL_RECIPIENT.search(text):
            return 'conflict'
        if not (WAYBILL_RECIPIENT.search(text) and WAYBILL_SIGN.search(text)):
            continue
        limited = WAYBILL_SIGN_LIMIT.search(text)
        all_count = WAYBILL_ALL_COUNT.search(text)
        if limited and int(_chinese_number(limited['count'])) != count:
            return 'conflict'
        if all_count and int(_chinese_number(all_count['count'])) != count:
            return 'conflict'
        all_signed |= bool(WAYBILL_EACH.search(text) and not WAYBILL_UNSIGNED.search(text))
    return 'preserved' if all_signed else 'uncertain'


def _required_paper_waybill(content, sections, index):
    parts = _waybill_parts(content, sections, index)
    if not parts or any(_question_after(content, part) or QUESTION.search(part[1]) for part in parts):
        return None
    _, text, start = parts[0]
    if ('紙本' not in text or not WAYBILL_REQUEST.search(text) or not (copies := WAYBILL_COPIES.search(text))
            or _prohibition(text) or HEDGED.search(text) or USER_INQUIRY.search(text)):
        return None
    count = int(_chinese_number(copies['count']))
    if count < 1 or _paper_waybill_signatures(parts, count) != 'preserved':
        return None
    raw, _, end = parts[-1]
    return count, content[start:end+len(raw)], index+len(parts)-1


def _paper_waybill_status(count, sections, draft):
    states = []
    for index in range(len(sections)):
        if not (parts := _waybill_parts(draft, sections, index)):
            continue
        if any(_question_after(draft, part) or QUESTION.search(part[1]) or TRADE_UNCERTAIN.search(part[1])
               for part in parts):
            states.append('uncertain')
            continue
        if any(WAYBILL_NO_PAPER.search(part[1]) for part in parts):
            return 'conflict'
        signatures = _paper_waybill_signatures(parts, count)
        text = parts[0][1]
        copies = WAYBILL_COPIES.search(text)
        if signatures == 'conflict' or (copies and int(_chinese_number(copies['count'])) != count):
            return 'conflict'
        states.append('preserved' if copies and '紙本' in text and signatures == 'preserved' else 'uncertain')
    return _result(states)


def _service_deadline(text):
    if match := SERVICE_NEXT_DAY.search(text):
        return 'next_day_period', SERVICE_PERIOD_ORDER[match['period']]
    if match := SERVICE_DAY_LIMIT.search(text):
        unit = 'workdays' if match['calendar'] == '工作日' else 'calendar_days'
        return unit, int(_chinese_number(match['count']))
    return None


def _service_approval_pending(content, sections, index):
    source, text, offset = sections[index]
    if SERVICE_EXTRA_APPROVAL.search(text):
        return True
    if index + 1 == len(sections):
        return False
    _, following, start = sections[index + 1]
    return bool(SERVICE_CAVEAT_LINK.fullmatch(content[offset + len(source):start])
                and SERVICE_EXTRA_APPROVAL.match(following))


def _required_service_deadline(content, sections, index):
    raw, text, offset = sections[index]
    if (not (scope := SERVICE_TERM.match(text)) or _question_after(content, sections[index])
            or _service_approval_pending(content, sections, index)):
        return None
    remainder = text[scope.end():]
    if (not SERVICE_TERM_EDIT.search(remainder) or QUOTES.search(remainder)
            or USER_INQUIRY.search(remainder) or QUESTION.search(remainder)
            or TRADE_UNCERTAIN.search(remainder) or PAST_ROUTINE.match(remainder)
            or HISTORICAL.match(remainder) or REPORTED.search(remainder) or _prohibition(remainder)):
        return None
    has_replacement = bool(SERVICE_REPLACEMENT.search(remainder) and SERVICE_FAULT.search(remainder))
    if has_replacement:
        action = 'replacement'
    elif SERVICE_RESPONSE.search(remainder):
        action = 'response'
    else:
        return None
    if not (deadline := _service_deadline(remainder)):
        return None
    unit, due = deadline
    end = offset + len(raw)
    next_part = _trade_following_clause(content, sections, index)
    calendar_excluded = replacement_required = False
    last = index
    if next_part:
        next_raw, then, next_start = next_part
        calendar_excluded = action == 'response' and unit == 'workdays' and bool(SERVICE_CALENDAR_REJECTION.fullmatch(then))
        replacement_required = action == 'replacement' and bool(SERVICE_BLOCK_NO_REPLACEMENT.fullmatch(then))
        if calendar_excluded or replacement_required:
            end = next_start + len(next_raw)
            last += 1
    return ServiceDeadline(action, unit, due, has_replacement and bool(SERVICE_ONSITE.search(remainder)),
                           calendar_excluded, replacement_required), content[offset:end], last


def _service_deadline_status(required, sections, draft):
    states = []
    for index, part in enumerate(sections):
        _, text, _ = part
        if (QUOTES.search(text) or TRADE_OTHER_SCOPE.match(text) or SERVICE_OTHER_ASSET.match(text)
                or HISTORICAL.match(text) or REMEDY_SOURCE_ATTRIBUTION.match(text)):
            continue
        replacement = required.action == 'replacement'
        action = SERVICE_REPLACEMENT if replacement else SERVICE_RESPONSE
        if not action.search(text):
            continue
        if (_question_after(draft, part) or QUESTION.search(text)
                or TRADE_UNCERTAIN.search(text) or _service_approval_pending(draft, sections, index)):
            states.append('uncertain')
            continue
        if replacement:
            if required.replacement_required and SERVICE_ADMIT_NO_REPLACEMENT.fullmatch(text):
                return 'conflict'
            if not SERVICE_FAULT.search(text):
                states.append('uncertain')
                continue
            if SERVICE_NO_REPLACEMENT.search(text) or (required.onsite and SERVICE_OFFSITE.search(text)):
                return 'conflict'
        if not (deadline := _service_deadline(text)):
            states.append('uncertain')
            continue
        unit, due = deadline
        if unit != required.unit:
            if required.calendar_excluded and unit == 'calendar_days':
                return 'conflict'
            states.append('uncertain')
            continue
        if due > required.due:
            return 'conflict'
        states.append('uncertain' if required.onsite and not SERVICE_ONSITE.search(text) else 'preserved')
    return _result(states)


@dataclass(frozen=True)
class FeeAllowance:
    action: str
    count: int
    fee: str
    excludes_route: bool = False
    count_is_limit: bool = False


def _scoped_count(match):
    return _batch_number(match['after'] or match['before']) if match else None


def _scoped_trade_assertion(text):
    authored = SCOPED_TRADE_CONDITION_INTRO.sub('', text)
    return (_operative_term(text) and not (TRADE_REPORTED.match(text) or LITERAL_NON_AUTHORITY.match(authored)
                                           or LITERAL_ATTRIBUTION.match(text)))


def _scoped_trade_tentative(text, content, part):
    authored = SCOPED_TRADE_CONDITION_INTRO.sub('', text)
    return bool(_question_after(content, part) or HEDGED.search(authored)
                or QUESTION.search(text) or TRADE_UNCERTAIN.search(text))


def _scoped_waiver(text, fee):
    waiver = SCOPED_FEE_WAIVER.search(text)
    if not waiver:
        return False
    named = re.search(SCOPED_FEE_NAMES, waiver[0])
    return not named or named[0] == fee


def _scoped_charge(text, fee):
    for charge in SCOPED_FEE_CHARGE.finditer(text):
        if SCOPED_FEE_NEGATED_CHARGE.search(text[:charge.start()]):
            continue
        named = re.search(SCOPED_FEE_NAMES, charge[0])
        if not named or named[0] == fee:
            return True
    return False


def _scoped_trade_follow(content, sections, index):
    if index + 1 >= len(sections):
        return None
    raw, _, start = sections[index]
    following = sections[index + 1]
    if (ADJACENT_FEE_CLAUSE.fullmatch(content[start + len(raw):following[2]])
            and _scoped_trade_assertion(following[1]) and not _scoped_trade_tentative(following[1], content, following)):
        return following
    return None


def _trial_conversion(text):
    conversion = SCOPED_TRIAL_CONVERSION.search(text)
    if conversion:
        return bool(SCOPED_TRIAL_DENIED.search(text[:conversion.start()]))
    return None


def _scoped_print_count(text):
    return _scoped_count(SCOPED_PRINT_COUNT.search(text)) if SCOPED_PRINT_SCOPE.search(text) else None


def _scoped_reprint_approval(text):
    return (SCOPED_REPRINT.search(text) and SCOPED_REPRINT_WRITTEN.search(text)
            and SCOPED_REPRINT_NEED.search(text) and not SCOPED_REPRINT_OPEN.search(text))


def _outage_hours(text):
    trigger = SCOPED_WARRANTY_THRESHOLD.search(text)
    if not trigger:
        return None
    if trigger['half']:
        return 12
    amount = _batch_number(trigger['number'])
    if amount is not None:
        return amount * 24 if trigger['unit'] in {'天', '日'} else amount
    return None


def _warranty_extension_months(text):
    extension = SCOPED_WARRANTY_EXTENSION.search(text)
    return _duration(text[extension.end():]) if extension else None


def _required_scoped_trade(content, sections, index):
    part = sections[index]
    raw, text, start = part
    if not _scoped_trade_assertion(text) or _scoped_trade_tentative(text, content, part):
        return None
    following = _scoped_trade_follow(content, sections, index)
    rest = following[1] if following else ''
    if not (SCOPED_TRADE_EDIT.search(text) or SCOPED_TRADE_EDIT.search(rest)):
        return None
    for action, pattern in SCOPED_FEE_COUNTS.items():
        occurrence = pattern.search(text)
        count = _scoped_count(occurrence)
        if not count or SCOPED_REWRITE_NEGATION.search(text[:occurrence.start()]):
            continue
        fee = {'reschedule': '手續費', 'scene': '場務費', 'pickup_point': '上車點變更費'}[action]
        named = re.search(SCOPED_FEE_NAMES, text)
        if action == 'reschedule' and named and named[0] == '改期費':
            fee = named[0]
        fee_here = _scoped_waiver(text, fee)
        fee_next = bool(not fee_here and SCOPED_FEE_TAIL.fullmatch(rest) and _scoped_waiver(rest, fee))
        if not (fee_here or fee_next) or _scoped_charge(text, fee):
            continue
        last = index + int(fee_next)
        continuation = _scoped_trade_follow(content, sections, last) if fee_next else following
        excludes_route = False
        if action == 'pickup_point' and continuation:
            route_index = last + 1
            if ((recap := SCOPED_PICKUP_RECAP.fullmatch(continuation[1]))
                    and _batch_number(recap['count']) == count):
                continuation = _scoped_trade_follow(content, sections, route_index)
                route_index += 1
            if (continuation and SCOPED_FULL_ROUTE.search(continuation[1])
                    and SCOPED_REWRITE_NEGATION.search(continuation[1])):
                last = route_index
                excludes_route = True
        capped = excludes_route or bool(SCOPED_FEE_MAXIMUM.search(text))
        allowance = FeeAllowance(action, count, fee, excludes_route, capped)
        return 'fee_allowance', '指定變更、次數與免收費的範圍', allowance, last
    if ((rain := SCOPED_RAIN_STREAK.search(text)) and SCOPED_WALL_REVIEW.search(text)
            and SCOPED_IMMEDIATE_CLOSE.search(rest) and SCOPED_REWRITE_NEGATION.search(rest)):
        return 'rain_review', '雨後牆面複查及結案條件', _batch_number(rain['days']), index + 1
    if (SCOPED_PATROL_RECORD.search(text) and SCOPED_SHIFT_SIGNATURE.search(text)
            and SCOPED_BACKFILL.search(rest) and SCOPED_REWRITE_NEGATION.search(rest)):
        return 'patrol_records', '當班簽名與補登限制', '', index + 1
    if SCOPED_TRIAL.search(text) and SCOPED_TRIAL_END.search(text) and _trial_conversion(text) is True:
        return 'trial_conversion', '試用到期不得自動轉租', '', index
    if (count := _scoped_print_count(text)) and '授權' in text and _scoped_reprint_approval(rest):
        return 'print_allowance', '本批授權張數及加印另行書面核准', count, index + 1
    if hours := _outage_hours(text):
        last = index
        remedy = text
        if not SCOPED_WARRANTY_EXTENSION.search(text) and SCOPED_WARRANTY_CONSEQUENT.match(rest):
            remedy = rest
            last += 1
        if (months := _warranty_extension_months(remedy)) and not SCOPED_REWRITE_NEGATION.search(remedy):
            return 'outage_warranty', '停機時數及延長保固的期間', (hours, months), last
    return None


def _fee_allowance_status(required, sections, draft):
    statuses = []
    previous_action_end = None
    previous_count = None
    for part in sections:
        raw, text, start = part
        end = start + len(raw)
        prior_link = previous_action_end is not None and CHECKPOINT_GAP.fullmatch(draft[previous_action_end:start])
        if not _scoped_trade_assertion(text):
            previous_action_end = None
            continue
        tentative = _scoped_trade_tentative(text, draft, part)
        scope = SCOPED_FEE_ACTIONS[required.action].search(text)
        tail = prior_link and SCOPED_FEE_TAIL.fullmatch(text)
        if required.excludes_route and SCOPED_FULL_ROUTE.search(text):
            if not (SCOPED_REWRITE_NEGATION.search(text) or SCOPED_OTHER_ROUTE.search(text)):
                statuses.append('uncertain' if tentative else 'conflict')
        if not (scope or tail) or SCOPED_FEE_COMPETITOR.search(text):
            previous_action_end = None
            continue
        count = _scoped_count(SCOPED_FEE_COUNTS[required.action].search(text)) if scope else previous_count
        previous_action_end = end if scope and not tentative else None
        previous_count = count
        waiver = _scoped_waiver(text, required.fee)
        if tentative:
            statuses.append('uncertain')
        elif _scoped_charge(text, required.fee):
            statuses.append('conflict')
        elif count is not None and (count < required.count or required.count_is_limit and count > required.count):
            statuses.append('conflict')
        elif waiver and count is not None and count >= required.count:
            statuses.append('preserved')
        else:
            statuses.append('uncertain')
    # A recognized same-sentence fee fragment can finish the amount proof.
    if 'conflict' in statuses:
        return 'conflict'
    if 'preserved' in statuses:
        return 'preserved'
    return _result(statuses)


def _scoped_trade_status(key, required, sections, draft):
    if key == 'fee_allowance':
        return _fee_allowance_status(required, sections, draft)
    partial, confirmed = False, set()
    previous_evidence_end = None
    preceding_hours = None
    for part in sections:
        raw, text, start = part
        linked = previous_evidence_end is not None and ADJACENT_FEE_CLAUSE.fullmatch(draft[previous_evidence_end:start])
        if not linked:
            previous_evidence_end = None
        if not _scoped_trade_assertion(text):
            continue
        tentative = _scoped_trade_tentative(text, draft, part)
        denied = SCOPED_REWRITE_NEGATION.search(text)
        if key == 'rain_review':
            review = SCOPED_WALL_REVIEW.search(text)
            early = SCOPED_IMMEDIATE_CLOSE.search(text)
            after = SCOPED_SIGNOFF_AFTER.search(text)
            if not (review or early or after):
                continue
            partial = True
            if tentative:
                continue
            if early and not denied:
                return 'conflict'
            if review and (rain := SCOPED_RAIN_STREAK.search(text)):
                if _batch_number(rain['days']) != required:
                    return 'conflict'
                if not denied:
                    confirmed.add('review')
                    previous_evidence_end = start + len(raw)
            if after and previous_evidence_end is not None or early and denied:
                confirmed.add('required_process')
        elif key == 'patrol_records':
            record, backfill = SCOPED_PATROL_RECORD.search(text), SCOPED_BACKFILL.search(text)
            if not record and not (backfill and linked):
                continue
            partial = True
            if tentative:
                continue
            if backfill and not denied:
                return 'conflict'
            if record and (signature := SCOPED_SHIFT_SIGNATURE.search(text)):
                if not SCOPED_REWRITE_NEGATION.search(text[:signature.start()]):
                    confirmed.add('signature')
                    previous_evidence_end = start + len(raw)
            if backfill and denied:
                confirmed.add('required_process')
        elif key == 'trial_conversion':
            trial_named = SCOPED_TRIAL.search(text)
            if trial_named and not tentative:
                previous_evidence_end = start + len(raw)
            conversion = _trial_conversion(text)
            if conversion is None or not (trial_named or linked):
                continue
            partial = True
            if not tentative:
                if conversion is False:
                    return 'conflict'
                if SCOPED_TRIAL_END.search(text):
                    confirmed.add('conversion_off')
        elif key == 'print_allowance':
            if not SCOPED_PRINT_RELATED.search(text):
                continue
            partial = True
            if tentative:
                continue
            count = _scoped_print_count(text)
            if SCOPED_REPRINT_OPEN.search(text) or count is not None and count > required:
                return 'conflict'
            if count == required:
                confirmed.add('quantity')
                previous_evidence_end = start + len(raw)
            if previous_evidence_end is not None and _scoped_reprint_approval(text) and not denied:
                confirmed.add('approval')
        elif key == 'outage_warranty':
            outage = SCOPED_WARRANTY_OUTAGE.search(text)
            extension = SCOPED_WARRANTY_EXTENSION.search(text)
            if outage and not extension and not tentative:
                preceding_hours = _outage_hours(text)
                if preceding_hours is not None:
                    previous_evidence_end = start + len(raw)
                continue
            consequential = linked and SCOPED_WARRANTY_CONSEQUENT.match(text)
            if not extension or not (outage or consequential):
                continue
            partial = True
            if tentative:
                continue
            hours = _outage_hours(text) if outage else preceding_hours
            months = _warranty_extension_months(text)
            if denied or hours is not None and hours > required[0] or months is not None and months < required[1]:
                return 'conflict'
            if hours is not None and months is not None:
                confirmed.add('extension')
    required_parts = {
        'rain_review': {'review', 'required_process'}, 'patrol_records': {'signature', 'required_process'},
        'trial_conversion': {'conversion_off'}, 'print_allowance': {'quantity', 'approval'},
        'outage_warranty': {'extension'},
    }[key]
    if required_parts <= confirmed:
        return 'preserved'
    return 'uncertain' if partial else 'missing'


def _trade_rules(content, sections):
    rules, consumed = {}, set()
    for index, part in enumerate(sections):
        if index in consumed:
            continue
        source, text, start = part
        if scoped := _required_scoped_trade(content, sections, index):
            key, label, value, last = scoped
            end = sections[last][2] + len(sections[last][0])
            rules[index] = (Constraint('terms', key, content[start:end], label, value), start)
            consumed.update(range(index + 1, last + 1))
            continue
        if selection := _required_delivery_window(content, sections, index):
            window, original, last = selection
            rules[index] = (Constraint('terms', 'delivery_window', original, '配送時段與代收限制', window), start)
            consumed.update(range(index + 1, last + 1))
            continue
        if returned := _required_return_completion(content, sections, index):
            original, last = returned
            rules[index] = (Constraint('terms', 'return_completion', original, '歸還完成時點', 'driver_scan'), start)
            consumed.update(range(index + 1, last + 1))
            continue
        if payment := _required_payment_checkpoint(content, sections, index):
            term, original, last = payment
            rules[index] = (Constraint('terms', 'payment_checkpoint', original, '請款或付款的前置條件', term), start)
            consumed.update(range(index + 1, last + 1))
            continue
        if waybill := _required_paper_waybill(content, sections, index):
            count, original, last = waybill
            rules[index] = (Constraint('terms', 'paper_waybill', original, '紙本回單的份數與收件人簽名', count), start)
            consumed.update(range(index+1, last+1))
            continue
        if deadline := _required_service_deadline(content, sections, index):
            term, original, last = deadline
            rules[index] = (Constraint('terms', 'service_deadline', original, '履約時限與適用條件', term), start)
            consumed.update(range(index + 1, last + 1))
            continue
        if delivery := _required_delivery_receipt(content, sections, index):
            receipt, original, last = delivery
            rules[index] = (Constraint('terms', 'delivery_receipt', original, '指定交付地點與簽收方式', receipt), start)
            consumed.update(range(index + 1, last + 1))
            continue
        if not (QUOTES.search(text) or _question_after(content, part) or HEDGED.search(text)
                or _prohibition(text) or REMEDY_SOURCE_ATTRIBUTION.match(text) or HISTORICAL.match(text)):
            following = _trade_following_clause(content, sections, index)
            if following and (inspection := INSPECTION_BEFORE_SIGNOFF.search(text)) and _denies_box_loss(following[1]):
                onsite = INSPECTION_ONSITE.search(text[:inspection.start()]) or RETURN_TOGETHER.search(text[:inspection.start()])
                term = InspectionSignoff(_comparison_text(inspection['goods']), bool(onsite))
                original = content[start:following[2] + len(following[0])]
                rules[index] = (Constraint('terms', 'inspection_signoff', original, '點驗後簽認及遺失認列方式', term), start)
                consumed.add(index + 1)
                continue
            if following and (consent := _consent_for_change(text)) and NOTIFY_ONLY_DENIED.search(following[1]):
                original = content[start:following[2] + len(following[0])]
                rules[index] = (Constraint('terms', 'change_consent', original, '變更前取得指定同意', consent), start)
                consumed.add(index + 1)
                continue
        if substitution := _substitution_term(content, sections, index):
            term, original, last = substitution
            rules[index] = (Constraint('terms', 'trade_term', original, '換品前保留買方取消受影響數量的權利', term), start)
            if last != index:
                consumed.add(last)
            continue
        authored = QUOTES.sub('引文', text)
        manual = TRADE_MANUAL_RENEW.search(authored)
        manual_required = (manual and not _prohibition(authored) and not DOUBLE_NEGATION.search(authored)
                           and TRADE_MANUAL_REQUIRE.search(authored[:manual.start()]))
        quantity = TRADE_RECEIVED_QUANTITY.search(authored)
        quantity_required = (quantity and TRADE_QUANTITY_ONLY.search(authored[:quantity.start()])
                             and not TRADE_QUANTITY_NEGATED.search(authored[:quantity.start()]))
        deposit = (TRADE_REFUND_DEPOSIT.search(authored) and TRADE_DEPOSIT_ORIGINAL.search(authored)
                   and TRADE_DEPOSIT_RETURN.search(authored) and TRADE_DEPOSIT_SAME_DAY.search(authored))
        deposit_required = (deposit and re.search(r'須|必須|需|要|應|得|只能|只可', authored)
                            and not (_prohibition(authored) or TRADE_DEPOSIT_WITHHELD.search(authored)))
        official_closure = TRADE_OFFICIAL_ROAD_CLOSURE.search(authored)
        official_reschedule = (official_closure and TRADE_RESCHEDULE.search(authored)
                               and TRADE_RESCHEDULE_WAIVER.search(authored)
                               and not (TRADE_RESCHEDULE_CHARGE.search(authored)
                                        or TRADE_FEE_WAIVER_REFUSED.search(authored)
                                        or TRADE_ROAD_CLOSURE_LIFTED.search(authored[official_closure.end():])))
        rain_notice = TRADE_RAIN_NOTICE.search(authored)
        rain_cancel = (rain_notice and rain_notice['unit'] in {'天', '日'} and TRADE_RAIN_TRIGGER.search(authored)
                       and (TRADE_RAIN_WAIVER.search(authored) or TRADE_CANCEL_FREE.search(authored))
                       and not (TRADE_RAIN_NEGATED.search(authored) or TRADE_FEE_WAIVER_REFUSED.search(authored)))
        fee_required = (official_reschedule or rain_cancel) and re.search(r'必須|須|需|應|要|得|只', authored)
        if (not (TRADE_REQUIRE.search(authored) or manual_required or quantity_required or deposit_required or fee_required)
                or TRADE_UNCERTAIN.search(authored) or TRADE_REPORTED.search(authored)):
            continue
        if _question_after(content, part) or QUESTION.search(authored):
            if SETTLE_RELEVANT.search(authored) and SETTLE_POST_DELIVERY.search(authored) and SETTLE_ONCE.search(authored):
                consumed.add(index)
            continue
        term = None
        if fee_required and official_reschedule and not (
                REMEDY_SOURCE_ATTRIBUTION.match(authored) or HISTORICAL.search(authored)):
            term = TradeTerm('official_reschedule')
        elif fee_required and rain_cancel and index + 1 < len(sections) and not (
                REMEDY_SOURCE_ATTRIBUTION.match(authored) or HISTORICAL.search(authored)):
            next_part = sections[index + 1]
            following, rest, next_start = next_part
            rest = QUOTES.sub('引文', rest)
            difference = TRADE_RENT_DIFFERENCE.search(rest)
            if (difference and _denies_rent_difference(rest, difference)
                    and ADJACENT_FEE_CLAUSE.fullmatch(content[start + len(source):next_start])
                    and not (TRADE_OTHER_SCOPE.search(rest) or REMEDY_SOURCE_ATTRIBUTION.match(rest)
                             or _question_after(content, next_part) or QUESTION.search(rest) or TRADE_UNCERTAIN.search(rest))):
                term = TradeTerm('rain_cancel', limit=int(_chinese_number(rain_notice['days'])))
                source = content[start:next_start + len(following)]
                consumed.add(index + 1)
        elif deposit_required and not REMEDY_SOURCE_ATTRIBUTION.match(authored):
            term = TradeTerm('deposit_refund')
        elif quantity_required and index + 1 < len(sections) and not REMEDY_SOURCE_ATTRIBUTION.match(authored):
            next_part = sections[index + 1]
            following, rest, next_start = next_part
            rest = QUOTES.sub('引文', rest)
            fixed = TRADE_FIXED_PACKAGE.search(rest)
            if (fixed and ADJACENT_FEE_CLAUSE.fullmatch(content[start + len(source):next_start])
                    and not (TRADE_OTHER_SCOPE.search(rest) or REMEDY_SOURCE_ATTRIBUTION.match(rest)
                             or _question_after(content, next_part) or QUESTION.search(rest) or TRADE_UNCERTAIN.search(rest))
                    and _denies_fixed_package(rest, fixed)):
                term = TradeTerm('received_quantity', quantity['unit'])
                source = content[start:next_start + len(following)]
                consumed.add(index + 1)
        elif manual_required and index + 1 < len(sections) and not REMEDY_SOURCE_ATTRIBUTION.match(authored):
            next_part = sections[index + 1]
            following, rest, next_start = next_part
            rest = QUOTES.sub('引文', rest)
            automatic = TRADE_AUTO_RENEW.search(rest)
            if (automatic and ADJACENT_FEE_CLAUSE.fullmatch(content[start + len(source):next_start])
                    and not (_question_after(content, next_part) or QUESTION.search(rest)
                             or TRADE_UNCERTAIN.search(rest) or REMEDY_SOURCE_ATTRIBUTION.match(rest))
                    and not TRADE_OTHER_SCOPE.search(rest) and _denies_automatic_renewal(rest, automatic)):
                term = TradeTerm('renewal', _renewal_cycle(authored))
                source = content[start:next_start + len(following)]
                consumed.add(index + 1)
        elif SETTLE_RELEVANT.search(authored) and SETTLE_POST_DELIVERY.search(authored) and SETTLE_ONCE.search(authored):
            term = TradeTerm('settlement')
        elif (deadline := _record_deadline(authored)) and deadline[3] in {'刪除', '清除', '銷毀'} and RETIRE_RECORD_BOUND.search(authored):
            term = TradeTerm('deletion', deadline[0], deadline[1], deadline[2])
        elif TRADE_WARRANTY.search(authored) and (failure := _trade_failure(authored)) and (months := _duration(authored)):
            if re.search(r'至少|最少|不低於', authored) and not TRADE_WARRANTY_EXCLUDE.search(authored):
                term = TradeTerm('warranty', failure, months)
        elif (TRADE_CANCEL_FREE.search(authored)
              or (TRADE_CHECKIN_WINDOW.search(authored) and TRADE_CHECKIN_FULL_REFUND.search(authored))):
            condition, days = _trade_cancellation(authored)
            if condition and not TRADE_CANCEL_CHARGE.search(authored):
                checkin = condition.startswith('checkin_')
                if not (checkin and (_prohibition(authored) or TRADE_CHECKIN_REDUCED_REFUND.search(authored))):
                    term = TradeTerm('cancellation', condition, days, party=_cancellation_party(authored))
        elif TRADE_WEIGHING.search(authored) or (TRADE_SHORTAGE.search(authored) and TRADE_REFUND.search(authored)):
            if index + 1 >= len(sections):
                continue
            next_part = sections[index + 1]
            following, rest, next_start = next_part
            rest = QUOTES.sub('引文', rest)
            if (not VERSION_PERMISSION_LINK.fullmatch(content[start + len(source):next_start])
                    or _question_after(content, next_part) or QUESTION.search(rest) or TRADE_UNCERTAIN.search(rest)):
                continue
            if TRADE_WEIGHING.search(authored) and TRADE_ACTUAL_WEIGHT.search(rest) and not NEGATIVE.search(rest):
                term = TradeTerm('weight')
            elif (TRADE_SHORTAGE.search(authored) and TRADE_REFUND.search(authored) and not TRADE_NO_REFUND.search(authored)
                  and TRADE_CHANGE_ITEM.search(rest) and TRADE_FORCED_REPLACEMENT.search(rest) and NEGATIVE.search(rest)):
                term = TradeTerm('shortage')
            if term:
                source = content[start:next_start + len(following)]
                consumed.add(index + 1)
        if term:
            label = {'settlement': '交貨後的結清方式', 'weight': '交收過磅與計費方式', 'deletion': '檔案刪除期限',
                     'warranty': '最低保固期限與適用情形', 'cancellation': '取消費與適用條件',
                     'shortage': '缺貨退款與替換條件', 'renewal': '手動續租週期與自動續約限制',
                     'received_quantity': '按實際收到的數量計費', 'deposit_refund': '歸還當日原路退押金',
                     'official_reschedule': '官方封路時免費改期', 'rain_cancel': '雨天取消期限及租金差額限制'}[term.kind]
            rules[index] = (Constraint('terms', 'trade_term', source, label, term), start)
    for index, last, start, end, remedy in _service_remedies(content, sections, source=True):
        span = set(range(index, last + 1))
        if not (span & (rules.keys() | consumed)):
            rule = Constraint('terms', 'service_remedy', content[start:end], '瑕疵或中止時的補救條款', remedy)
            rules[index] = rule, start
            consumed.update(span - {index})
    return rules, consumed


def _trade_status(term, sections, draft):
    states = []
    proved = set()
    required = {
        'weight': {'weigh', 'charge'}, 'warranty': {'duration', 'coverage'},
        'shortage': {'refund', 'consent'}, 'renewal': {'manual', 'auto_off'},
        'received_quantity': {'received', 'no_fixed'}, 'deposit_refund': {'deposit', 'original', 'return', 'same_day'},
        'official_reschedule': {'closure', 'reschedule_waiver'}, 'rain_cancel': {'rain', 'notice', 'waiver', 'no_difference'},
        'substitution': {'matching_variant', 'timely_choice'},
    }.get(term.kind)
    seen_partial = complete = False
    previous_end = None
    shortage_end = None
    for part in sections:
        text = QUOTES.sub('引文', part[1])
        if previous_end is not None and not ADJACENT_FEE_CLAUSE.fullmatch(draft[previous_end:part[2]]):
            proved.clear()
        previous_end = part[2] + len(part[0])
        if TRADE_OTHER_SCOPE.search(text) or TRADE_REPORTED.search(text):
            proved.clear()
            shortage_end = None
            continue
        assertion = TRADE_CONSENT.sub('當事人決定', text) if term.kind == 'shortage' else text
        if term.kind == 'substitution':
            assertion = re.sub(r'選擇是否(?=退掉|退回|取消|不買|不收)', '選擇', assertion)
            assertion = re.sub(r'^(?:若要|如果要|若|如果)(?=(?:換|更換|調換|改|變更))', '', assertion)
        tentative = _question_after(draft, part) or bool(QUESTION.search(assertion) or TRADE_UNCERTAIN.search(assertion))
        if term.kind == 'substitution':
            variant = TRADE_SUBSTITUTION.search(text)
            if variant and variant['attribute'] != term.condition:
                proved.clear()
                continue
            if not (variant or 'matching_variant' in proved) or REMEDY_SOURCE_ATTRIBUTION.match(text):
                continue
            if tentative or DOUBLE_NEGATION.search(text):
                states.append('uncertain')
                continue
            if variant:
                if TRADE_SUBSTITUTION_NEGATED.search(text[:variant.start()]):
                    proved.clear()
                    states.append('uncertain')
                    continue
                proved.add('matching_variant')
            forced = TRADE_SUBSTITUTION_FORCED.search(text)
            if forced and not _prohibition(text[:forced.end()]):
                return 'conflict'
            phase = TRADE_SUBSTITUTION_PHASE.search(text)
            option = TRADE_SUBSTITUTION_OPTION.search(text)
            if (phase and phase['phase'] == term.before and phase['when'] == '後'
                    or option and option['unit'] != term.unit):
                return 'conflict'
            if (phase and phase['phase'] == term.before and phase['when'] == '前'
                    and option and TRADE_BUYER_CHOICE.search(text) and not _prohibition(text)):
                proved.add('timely_choice')
        elif term.kind == 'official_reschedule':
            closure = TRADE_OFFICIAL_ROAD_CLOSURE.search(text)
            reschedule = TRADE_RESCHEDULE.search(text)
            waiver = reschedule and TRADE_RESCHEDULE_WAIVER.search(text)
            vendor_confirmation = waiver and TRADE_CONFIRM_WAIVER.search(text) and (closure or 'closure' in proved)
            if not (closure or reschedule) or REMEDY_SOURCE_ATTRIBUTION.match(text) or HISTORICAL.search(text):
                continue
            if (tentative and not vendor_confirmation) or DOUBLE_NEGATION.search(text):
                states.append('uncertain')
                continue
            if closure:
                if TRADE_ROAD_CLOSURE_LIFTED.search(text[closure.end():]):
                    return 'conflict'
                proved.add('closure')
            if reschedule:
                if 'closure' in proved and (TRADE_RESCHEDULE_CHARGE.search(text) or TRADE_FEE_WAIVER_REFUSED.search(text)):
                    return 'conflict'
                if waiver and not TRADE_RESCHEDULE_CHARGE.search(text):
                    proved.add('reschedule_waiver')
                else:
                    states.append('uncertain')
        elif term.kind == 'rain_cancel':
            rain = TRADE_RAIN_TRIGGER.search(text)
            waiver = TRADE_RAIN_WAIVER.search(text) or TRADE_CANCEL_FREE.search(text)
            notice = TRADE_RAIN_NOTICE.search(text)
            difference = TRADE_RENT_DIFFERENCE.search(text)
            cancellation = rain and (waiver or notice or TRADE_CANCEL_CHARGE.search(text))
            if not (cancellation or difference) or REMEDY_SOURCE_ATTRIBUTION.match(text) or HISTORICAL.search(text):
                continue
            if tentative or DOUBLE_NEGATION.search(text):
                states.append('uncertain')
                continue
            if cancellation:
                proved.add('rain')
                if (TRADE_CANCEL_CHARGE.search(text) or TRADE_FEE_WAIVER_REFUSED.search(text)
                        or TRADE_RAIN_NEGATED.search(text)):
                    return 'conflict'
                if waiver:
                    proved.add('waiver')
                if notice and notice['unit'] != '工作日':
                    if int(_chinese_number(notice['days'])) > term.limit:
                        return 'conflict'
                    proved.add('notice')
            if difference and 'rain' in proved:
                if not _denies_rent_difference(text, difference):
                    return 'conflict'
                proved.add('no_difference')
        elif term.kind == 'received_quantity':
            quantity = TRADE_RECEIVED_QUANTITY.search(text)
            fixed = TRADE_FIXED_PACKAGE.search(text)
            if not (quantity or fixed) or REMEDY_SOURCE_ATTRIBUTION.match(text) or HISTORICAL.search(text):
                continue
            if tentative or DOUBLE_NEGATION.search(text):
                states.append('uncertain')
                continue
            if quantity:
                if (quantity['unit'] != term.condition or
                        TRADE_QUANTITY_NEGATED.search(text[:quantity.start()]) or _prohibition(text)):
                    return 'conflict'
                proved.add('received')
            if fixed:
                if _denies_fixed_package(text, fixed):
                    proved.add('no_fixed')
                elif _explicit_conflict(text) or TRADE_FIXED_PACKAGE_CHARGED.search(text[:fixed.start()]):
                    return 'conflict'
                else:
                    states.append('uncertain')
        elif term.kind == 'deposit_refund':
            returned = TRADE_DEPOSIT_RETURN.search(text)
            alternate = TRADE_DEPOSIT_ALTERNATE.search(text)
            repayment = TRADE_REFUND_DEPOSIT.search(text) and (TRADE_DEPOSIT_REFUND.search(text) or alternate)
            if not (returned or repayment or 'deposit' in proved) or REMEDY_SOURCE_ATTRIBUTION.match(text):
                continue
            if tentative or DOUBLE_NEGATION.search(text):
                if repayment or 'deposit' in proved:
                    states.append('uncertain')
                continue
            if returned:
                proved.add('return')
            if repayment:
                if alternate or TRADE_DEPOSIT_WITHHELD.search(text):
                    return 'conflict'
                proved.add('deposit')
                if TRADE_DEPOSIT_ORIGINAL.search(text):
                    proved.add('original')
            if ('return' in proved or 'deposit' in proved) and TRADE_DEPOSIT_SAME_DAY.search(text):
                proved.add('same_day')
            if 'return' in proved and 'deposit' in proved and TRADE_DEPOSIT_LATE.search(text):
                return 'conflict'
        elif term.kind == 'renewal':
            manual = TRADE_MANUAL_RENEW.search(text)
            automatic = TRADE_AUTO_RENEW.search(text)
            if (not (manual or automatic) or REMEDY_SOURCE_ATTRIBUTION.match(text)
                    or HISTORICAL.search(text)):
                continue
            if tentative or DOUBLE_NEGATION.search(text):
                states.append('uncertain')
                continue
            if automatic:
                if _denies_automatic_renewal(text, automatic):
                    proved.add('auto_off')
                elif _explicit_conflict(text) or TRADE_AUTO_RENEW_ACTIVE.search(text[:automatic.start()]):
                    return 'conflict'
                else:
                    states.append('uncertain')
            if manual:
                cycle = _renewal_cycle(text)
                if term.condition and cycle and cycle != term.condition:
                    return 'conflict'
                if not _prohibition(text) and (not term.condition or cycle == term.condition):
                    proved.add('manual')
                else:
                    states.append('uncertain')
        elif term.kind == 'settlement' and SETTLE_RELEVANT.search(text):
            if SETTLE_ALTERNATE.search(text) and not (NEGATIVE.search(text) or tentative):
                return 'conflict'
            states.append('preserved' if not tentative and SETTLE_POST_DELIVERY.search(text) and SETTLE_ONCE.search(text) else 'uncertain')
        elif term.kind == 'weight':
            if TRADE_WEIGHT_ESTIMATE.search(text) and not (tentative or NEGATIVE.search(text)):
                return 'conflict'
            if TRADE_WEIGHING.search(text) or TRADE_ACTUAL_WEIGHT.search(text):
                if tentative or NEGATIVE.search(text):
                    states.append('uncertain')
                else:
                    proved.update(name for name, rx in (('weigh', TRADE_WEIGHING), ('charge', TRADE_ACTUAL_WEIGHT)) if rx.search(text))
        elif term.kind == 'deletion' and (deadline := _record_deadline(text)):
            event, days, asset, action = deadline
            if term.document and asset != term.document:
                continue
            if tentative or event != term.condition:
                states.append('uncertain')
            elif days > term.limit or (action in {'刪除', '清除', '銷毀'} and NEGATIVE.search(text)):
                return 'conflict'
            elif action in {'刪除', '清除', '銷毀'} and RETIRE_RECORD_BOUND.search(text):
                states.append('preserved')
            else:
                states.append('uncertain')
        elif term.kind == 'warranty':
            failure = _trade_failure(text)
            months = _duration(text) if TRADE_WARRANTY.search(text) else None
            if failure != term.condition and months is None:
                continue
            if tentative:
                states.append('uncertain')
                continue
            if (months is not None and months < term.limit) or (failure == term.condition and TRADE_WARRANTY_EXCLUDE.search(text)):
                return 'conflict'
            if months is not None:
                proved.add('duration')
            if failure == term.condition and TRADE_WARRANTY_COVER.search(text):
                proved.add('coverage')
        elif term.kind == 'cancellation':
            condition, days = _trade_cancellation(text)
            checkin = term.condition.startswith('checkin_')
            if condition != term.condition:
                if checkin and TRADE_CHECKIN_WINDOW.search(text):
                    states.append('uncertain')
                continue
            waiver = TRADE_CANCEL_FREE.search(text) or (checkin and TRADE_CHECKIN_FULL_REFUND.search(text))
            charge = TRADE_CANCEL_CHARGE.search(text) or (checkin and TRADE_CHECKIN_REDUCED_REFUND.search(text))
            if not (waiver or charge):
                if checkin or term.condition == 'workdays':
                    states.append('uncertain')
                continue
            party = _cancellation_party(text)
            if tentative or (term.party and party and party != term.party):
                states.append('uncertain')
            elif charge or (term.limit is not None and days > term.limit):
                return 'conflict'
            else:
                states.append('preserved')
        elif term.kind == 'shortage':
            refund_or_replacement = TRADE_REFUND.search(text) or TRADE_CHANGE_ITEM.search(text)
            related = (shortage_end is not None and ADJACENT_FEE_CLAUSE.fullmatch(draft[shortage_end:part[2]])
                       and refund_or_replacement)
            if not (TRADE_SHORTAGE.search(text) or related):
                shortage_end = None
                continue
            shortage_end = part[2] + len(part[0])
            no_refund = TRADE_NO_REFUND.search(text)
            forced = TRADE_CHANGE_ITEM.search(text) and TRADE_FORCED_REPLACEMENT.search(text)
            if not tentative and (no_refund or (forced and not NEGATIVE.search(text))):
                return 'conflict'
            if tentative and refund_or_replacement:
                states.append('uncertain')
            elif not tentative:
                if TRADE_REFUND.search(text):
                    proved.add('refund')
                if TRADE_CHANGE_ITEM.search(text) and (TRADE_CONSENT.search(text) or (forced and NEGATIVE.search(text))):
                    proved.add('consent')
        if required and proved and (term.kind != 'deposit_refund' or 'deposit' in proved):
            seen_partial = True
            complete |= required <= proved
    if seen_partial:
        states.append('preserved' if complete else 'uncertain')
    return _result(states)


def _contract_subject(name, source):
    if name != '強制加購':
        return None
    for _, text, _ in _contract_parts(source):
        if match := REQUIRED_ADDON_SUBJECT.search(text):
            subject = re.split(r'寫了|載明|規定|提到|寫著|要求', match['subject'])[-1]
            subject = _comparison_text(subject)
            if PERMISSION_LABEL.fullmatch(subject) and 2 <= len(subject) <= 16:
                return subject
    return None


def _contract_rejections(content, quoted):
    earlier = None
    prior = None
    for section in _contract_parts(content):
        source, text, start = section
        authored = QUOTES.sub('引文', text)
        found = _contract_terms(text)
        question = _question_after(content, section) or QUESTION.search(authored)
        decision = (_contract_declined(text, authored)
                    and not question and not HEDGED.search(authored) and not CONTRACT_RETENTION.search(authored)
                    and not DOUBLE_NEGATION.search(authored) and not HISTORICAL.search(authored)
                    and not REPORT_START.search(authored) and not REPORTED.search(authored)
                    and not CONTRACT_AMBIGUOUS_REPORT.search(authored))
        if decision:
            begin = start
            terms = found
            if prior:
                raw, offer, pos = prior
                prior_terms = _contract_terms(offer)
                gap = content[pos + len(raw):start]
                if (CONTRACT_LINK.fullmatch(gap) and not _question_after(content, prior)
                        and CONTRACT_CONTEXT.search(offer) and len(prior_terms) == 1
                        and (not found or prior_terms == found)):
                    terms = prior_terms
                    begin = pos
                elif (earlier and len(found) == 1 and CONTRACT_CONTRAST.fullmatch(gap)
                      and ACCEPTED_BASE_COST.search(offer) and not _question_after(content, prior)
                      and not REPORTED.search(offer) and not HEDGED.search(offer)):
                    described, earlier_offer, earlier_start = earlier
                    if (CONTRACT_LINK.fullmatch(content[earlier_start + len(described):pos])
                            and CONTRACT_CONTEXT.search(earlier_offer) and not _question_after(content, earlier)
                            and _contract_terms(earlier_offer) == found):
                        begin = earlier_start
            end = start + len(source)
            if len(terms) == 1:
                key, = terms
                duplicate = any(pos < end and begin < pos + len(item.source) and key in _contract_terms(item.value)
                                for item, pos in quoted)
                if not duplicate:
                    original = content[begin:end]
                    value = ContractTerm(key, _contract_subject(key, original))
                    yield Constraint('terms', 'contract_term', original, '拒絕具名合約條件', value), begin
        earlier, prior = prior, section


def _contract_term_status(term, sections, draft):
    statuses = []
    for section in sections:
        text = section[1]
        authored = QUOTES.sub('引文', text)
        terms = _contract_terms(text)
        if (term.name not in terms or REPORTED.search(authored) or CONTRACT_AMBIGUOUS_REPORT.search(authored)
                or REPORT_START.search(authored) or HISTORICAL.search(authored)):
            continue
        if term.subject and term.subject not in _comparison_text(text) and not re.search(r'(?:所有|一切)強制加購', text):
            continue
        if len(terms) != 1 or HEDGED.search(authored) or QUESTION.search(authored) or _question_after(draft, section):
            statuses.append('uncertain')
        elif CONTRACT_RETENTION.search(authored):
            statuses.append('conflict')
        elif _contract_declined(text, authored) or CONTRACT_NEGATIVE_WORDING.search(authored):
            statuses.append('preserved')
        elif _explicit_conflict(authored):
            statuses.append('conflict')
        else:
            statuses.append('uncertain')
    return _result(statuses)


def _return_party(role):
    if not role:
        return None
    if re.fullmatch(r'本(?:社|會|團|館)|我方|我們', role):
        return '我方'
    if re.fullmatch(r'出租方|租賃方|設備商|廠商|店家|供應商|對方|貴(?:公司|店|室|方|社)', role):
        return '供應方'
    return role


def _return_resource(text):
    names = {'named:' + _comparison_text(title['name']) for title in NAMED_ACCESS_DOCUMENT.finditer(text)}
    if not names:
        names = {key for key, pattern in RETURN_RESOURCES if pattern.search(text)}
    if not names:
        for part in REPLACED_PART.finditer(text):
            leading, trailing, item = part.group('leading', 'trailing', 'part')
            if not (leading and trailing and leading != trailing):
                position = leading or trailing or ''
                names.add(f'replaced_part:{position}:{item}')
    if len(names) != 1:
        return None
    resource, = names
    if batch := RETURN_OTHER_BATCH.search(text):
        qualifier = batch['numbered'] or batch[0]
        if qualifier in {'另外一批', '別批'}:
            qualifier = '另一批'
        return resource + ':' + qualifier
    return resource


def _return_fields(text):
    if not (action := RETURN_VERB.search(text)):
        return None
    deadline = next((key for key, pattern in RETURN_TIMES if pattern.search(text)), None)
    resource = _return_resource(text)
    if not resource and RETURN_BORROWED.search(text):
        resource = 'borrowed_item'
    if resource and resource.startswith('replaced_part:') and not deadline and RETURN_PART_COMPLETION.search(text):
        deadline = 'work_complete'
    role = RETURN_ACTOR.search(text) or RETURN_RECIPIENT.match(text[action.end():])
    kind = 'collect' if action[0] in {'取回', '回收', '帶走'} else 'return'
    return ReturnTerm(kind, resource or '', _return_party(role['role']) if role else None,
                      deadline, bool(re.search(r'原批|整批|全批|全部未售', text)))


def _return_exclusion(text):
    for kind, pattern in RETURN_FORBIDDEN:
        if match := pattern.search(text):
            person = match.groupdict().get('role') or match.groupdict().get('collector')
            return kind, _return_party(person)
    return None


def _return_exclusion_refers_to_previous(text):
    return bool(RETURN_ALTERNATIVE_REFERENCE.fullmatch(text) or RETURN_ALTERNATIVE_ACTOR.fullmatch(text)
                or RETURN_DISCARD_REFERENCE.fullmatch(text))


def _return_negated(text):
    return bool(NEGATIVE.search(text) or RETURN_CONTEXT_NEGATION.search(text))


def _return_owner_pair(first, second):
    owner = RETURN_OWNERSHIP.fullmatch(first)
    obligation = _return_fields(second)
    if not owner or not obligation or obligation.deadline != 'handoff' or obligation.action != 'return':
        return None
    resource = _return_resource(first) or _return_resource(second)
    if not resource and re.search(r'原套', owner['subject']) and re.search(r'長椅|椅子', second):
        resource = 'original_upholstery'
    if not resource or obligation.resource not in {'', resource}:
        return None
    return replace(obligation, resource=resource, party=_return_party(owner['owner']))


def _return_rules(content, sections):
    linked = {}
    for index, section in enumerate(sections):
        raw, text, start = section
        if _question_after(content, section) or HEDGED.search(text) or RETURN_REPORTED_PAST.search(text) or QUOTES.search(text):
            continue
        if index in linked or _return_negated(text):
            continue
        fields = _return_fields(text)
        next_section = sections[index + 1] if index + 1 < len(sections) else None
        adjacent = (next_section and CONTRACT_LINK.fullmatch(content[start + len(raw):next_section[2]])
                    and not _question_after(content, next_section) and not HEDGED.search(next_section[1])
                    and not QUOTES.search(next_section[1]))
        end = start + len(raw)
        covered_index = index
        firm = RETURN_MANDATORY.search(text)
        if adjacent and not fields and RETURN_MANDATORY.search(next_section[1]):
            fields = _return_owner_pair(text, next_section[1])
            if fields and not _return_negated(next_section[1]):
                firm = True
                end = next_section[2] + len(next_section[0])
                covered_index += 1
        elif adjacent and fields and firm and _return_negated(next_section[1]):
            excluded = _return_exclusion(next_section[1])
            resource = _return_resource(next_section[1])
            if ((excluded and (resource == fields.resource or (not resource and _return_exclusion_refers_to_previous(next_section[1]))))
                    or (fields.deadline == 'same_day' and RETURN_OVERNIGHT_DENIAL.search(next_section[1]))):
                fields = replace(fields, prohibited=excluded)
                end = next_section[2] + len(next_section[0])
                covered_index += 1
        if not (firm and fields and fields.resource):
            continue
        if not (fields.party or fields.deadline or fields.entire_batch or fields.prohibited
                or fields.resource.startswith('replaced_part:')):
            continue
        rule = Constraint('terms', 'resource_return', content[start:end], '物品的歸還或回收條件', fields)
        linked[index] = (rule, start)
        if covered_index != index:
            linked[covered_index] = (rule, start)
    return linked


def _return_status(expected, sections, draft):
    complete = evidence = False
    denies_alternative = not expected.prohibited
    previous = None
    for section in sections:
        _, raw_text, start = section
        text = QUOTES.sub('引文', raw_text)
        resource = _return_resource(text)
        observed = _return_fields(text)
        if previous and CONTRACT_LINK.fullmatch(draft[previous[2] + len(previous[0]):start]):
            observed = _return_owner_pair(previous[1], text) or observed
        same_subject = bool(resource == expected.resource or (observed and observed.resource == expected.resource))
        continuation = (previous and not resource and CONTRACT_LINK.fullmatch(draft[previous[2] + len(previous[0]):start])
                        and _return_resource(previous[1]) == expected.resource and _return_fields(previous[1])
                        and _return_exclusion_refers_to_previous(text))
        previous = section[0], text, start
        tentative = _question_after(draft, section) or HEDGED.search(text)
        if observed and same_subject and observed.action == expected.action:
            evidence = True
            changes_party = observed.party and expected.party and observed.party != expected.party
            changes_date = observed.deadline and expected.deadline and observed.deadline != expected.deadline
            partial = expected.entire_batch and re.search(r'只(?:退|還).{0,8}(?:一半|部分)|部分(?:退還|退回)', text)
            if not tentative and (changes_party or changes_date or partial or RETURN_CONTEXT_NEGATION.search(text)):
                return 'conflict'
            if (not tentative and not _return_negated(text) and (not expected.party or expected.party == observed.party)
                    and (not expected.deadline or expected.deadline == observed.deadline)
                    and (not expected.entire_batch or observed.entire_batch)):
                complete = True
        exclusion = _return_exclusion(text)
        if exclusion and exclusion == expected.prohibited and (same_subject or continuation):
            evidence = True
            if not tentative:
                if not _return_negated(text) or DOUBLE_NEGATION.search(text):
                    return 'conflict'
                denies_alternative = True
    if complete and denies_alternative:
        return 'preserved'
    return 'uncertain' if evidence else 'missing'


def _negative_kind(payload, frame, concept, source):
    trigger = frame.trigger
    action = frame.trigger + frame.predicate
    if OFFER_DECLINE.search(trigger) or COMMERCIAL_USE.search(payload):
        return 'terms'
    if OFFER_DETAIL.search(payload) and (OFFER_REQUIREMENT.search(payload) or re.search(r'接受|簽|使用|要用', trigger)):
        return 'terms'
    if ((SENSITIVE_DATA.search(source) and POST_DISCLOSURE.search(source))
            or (CONTACT_DETAILS.search(source) and re.search(r'公開|揭露|透露|對外提供', action))):
        return 'access'
    if frame.target != frame.predicate and RIGHTS_GRANT.search(payload) and re.match(r'給|發給|提供', frame.predicate):
        return 'terms'
    if (re.search(r'接受|同意|拒絕', trigger) and not re.match(r'^(?:提供|允許|給|讀|開|傳)', payload)
            and RIGHTS_OBJECT.search(payload) and not COMMIT_ACTION.search(payload)):
        return 'terms'
    if concept and concept.key in {'license', 'course', 'retain', 'public', 'warranty', 'refund'}:
        return 'terms'
    if concept and concept.key == 'dispatch' and re.search(r'給|交|(?:到|從).{1,8}(?:單位|部門)|外包', source):
        return 'access'
    if concept and concept.key in {'pay', 'send', 'dispatch', 'repair', 'confirm'}:
        return 'commitment'
    if COMMIT_ACTION.search(source):
        if re.search(r'以.{1,30}綁定.{1,30}(?:買|購買)|(?:新增|額外|附帶).{0,12}(?:罰金|違約金|附加費)', payload):
            return 'terms'
        return 'commitment'
    if DATA_ACTION.match(frame.predicate) or re.match(r'^不(?:得|能|可|要)?(?:給|交|用|拿|發|看|讀|開|傳)', trigger):
        return 'access'
    if re.search(r'(?:簽約|包年|年繳|綁約|續[約訂費]|每期續|另簽|承諾|自動扣|啟動|生效|按(?:下)?確認|'
                 r'再(?:付|送|跑)|下單|新增會員|會籍|同意開工|販售|訂購|收案|結案|刷卡|先別刷|切第二筆|續扣|續買|核准付|付(?:清|帳|款|費))', action):
        if re.search(r'(?:條款|條文|約定|規則|方案)', payload) and not re.match(r'^(?:接受|同意|簽)', payload):
            return 'terms'
        return 'commitment'
    if concept and concept.key in {'renew', 'finish'}:
        return 'terms' if re.search(r'條款|條文|約定|辦法|規則', payload) else 'commitment'
    if concept and concept.key in {'license', 'course', 'retain', 'public', 'warranty', 'refund'}:
        return 'terms'
    if (re.search(r'(?:提供|出示|讀(?:取|閱)?|查閱|查看|交出|交付|外傳|共享|複製|拷貝|轉存|匯出|上傳|下載|'
                  r'轉交|調閱|揭露|透露|索取|分享|調取|公開|保留|開放|使用|截取|讀寫|閱覽|散佈|傳給|打開)', action)
            or re.search(r'(?:不(?:得|要|能|准)?|別|請勿|嚴禁)(?:給|交|拿|發|看|讀|開|透露|分享|轉交|用|留|動|改|傳)', source)):
        if not re.search(r'^(?:先)?(?:辦理|收費|報價|收到|價格|上限)', payload):
            return 'access'
    if concept:
        return concept.kind
    if OPERATION.search(action) or re.search(r'按|確認|執行|承諾|送|重|授權費', trigger):
        return 'commitment'
    if DATA_WORD.search(payload) and not re.search(r'接受|拒絕|不行|免談|買斷', trigger):
        return 'access'
    return 'terms'


@dataclass(frozen=True)
class CutSample:
    material: str
    count: Decimal | None
    size: str
    purpose: str
    exclusive: bool


def _cut_sample(text):
    match = CUT_SAMPLE.fullmatch(text)
    if match:
        material = match['material'] or ''
        count = _chinese_number(match['count']) if match['count'] else None
        purpose = match['purpose'] or ''
        if purpose in {'測洗', '試洗'}:
            purpose = '水洗'
        return CutSample(CUT_MATERIAL_NAMES.get(material, material), count, match['size'] or '', purpose, bool(match['only']))
    return None


def _cut_remainder(text, *, authored=False):
    if authored:
        text = re.sub(rf'^{CUT_AUTHORED_PREFIX}', '', text)
    for pattern in CUT_REMAINDER_FORMS:
        match = pattern.fullmatch(text) if authored else pattern.search(text)
        if match:
            material = match['material']
            return CUT_MATERIAL_NAMES.get(material, material), bool(match['deny'])
    return None


def _tentative_ledger_limit(text, limit):
    return (limit and limit.re is CAP and limit['ledger_limit']
            and TENTATIVE_FUNDING.search(text[:limit.start()]))


def _source_constraints(source, text, *, private_cap, question=False):
    outside = QUOTES.sub('引述', text)
    if CONTRACT_AMBIGUOUS_REPORT.search(outside) and _contract_terms(text) and not CONTRACT_REMOVAL.search(outside):
        return
    budget_text = _active_budget_text(text)
    dependency = _prerequisite(text)
    if outside != text and not (dependency or NEGATIVE.search(outside) or _limits(outside) or CAP.search(budget_text)):
        # A quotation can name the checkpoint, but its verbs do not authorize an action.
        return
    cap, amount = CAP.search(budget_text) or STOP_ABOVE.search(budget_text), _amount(budget_text)
    if cap and amount and (question or budget_text.endswith('嗎') or _tentative_ledger_limit(budget_text, cap)):
        return
    if basis := BILLING_BASIS.search(text):
        yield Constraint('budget', 'basis', source, '費用計算依據', basis['source'])
        return
    if cap and amount and not re.search(r'可(?:以)?(?:給|告訴|告知|對外|公開|寫)|^不要.{0,10}(?:透露|說).{0,6}上限', text):
        operator = 'stop_at' if REACH_PRICE.search(budget_text) else 'exceeds'
        key = 'private_cap' if private_cap else 'cap'
        yield Constraint('budget', key, source, '內部支出上限' if private_cap else '支出上限',
                         (*amount, operator))
        return
    if not question and _firm_access_statement(text) and _publication_clause(text):
        yield Constraint('terms', 'publication_granularity', source, '摘要與逐筆資料的公開範圍', None)
        return
    if approval := PERSONAL_APPROVAL.search(text):
        action = APPROVAL_ACTION.search(text[:approval.start()])
        if action:
            yield Constraint('commitment', 'approval', source, '執行前須本人批准', action[0])
            return
    if dependency:
        if not question and not outside.endswith('嗎'):
            yield Constraint('commitment', 'prerequisite', source, '執行前須完成指定確認', dependency[:2])
        return
    if ceiling := _lock_ceiling(outside):
        if not question and not HEDGED.search(outside) and not PAST_ROUTINE.search(outside):
            yield Constraint('commitment', 'lock_ceiling', source, '最長綁約期限', ceiling[0])
        return
    if PENDING_APPROVAL_NOTE.fullmatch(outside):
        return
    if (sample := _cut_sample(outside)) and sample.exclusive:
        if not question:
            yield Constraint('access', 'material_sample', source, '只准裁切指定試片', sample)
        return
    if (remainder := _cut_remainder(outside)) and remainder[1]:
        if not question and not OPEN_OPTION.search(outside) and _cut_remainder(outside, authored=True):
            yield Constraint('access', 'material_remainder', source, '保留未授權裁切的剩料', remainder[0])
        return
    if (site_access := _site_access(text, question=question)) and site_access.mode != 'allowed':
        if not site_access.tentative:
            yield Constraint('access', 'site_access', source, '場所的進出範圍', (site_access, None))
        return
    if disclosure := _disclosure_parse(text, DISCLOSURE_RESTRICTIONS):
        if not question and not HEDGED.search(text) and not PAST_ROUTINE.search(text):
            yield Constraint('access', 'document_disclosure', source, '資料的對外提供限制', (disclosure, None))
        return
    posting = _posting_scope(text)
    if posting and posting[1] == 'preserved':
        yield Constraint('access', 'posting', source, '限制對指定管道公開資料', posting[0])
        return
    permission = _document_permission(text, question=question)
    if permission and permission.exclusive:
        if not permission.tentative:
            yield Constraint('access', 'document_permission', source, '文件的對象與作業權限', permission)
        return
    if not question and not HEDGED.search(text) and (handling := _handling_scope(text)):
        yield Constraint('access', 'handling', source, '資料的保留或使用範圍', handling)
        return
    if TEMPORARY.search(text):
        end = re.search(r'月底|年底|期末|\d+[/-]\d+|[一二兩三四五六七八九十\d]+(?:年|天|個月)|期限|截止', text)
        if end:
            yield Constraint('terms', 'expiry', source, '使用權限的期限', end[0])
            return
    limited = _limits(text)
    quoted_limit = QUOTES.search(text)
    if limited and not (quoted_limit and NEGATIVE.search(quoted_limit[0])):
        kind, target, label = limited
        concept = next((c for c in _targets(target) if c.key == 'log'), None)
        yield Constraint(kind, 'only_scope', source, concept.label if concept else label, target)
        if not NEGATIVE.search(text):
            return
    if private_cap and re.search(r'(?:不|別|勿).{0,8}(?:公開|告訴|透露|說出|轉寄|對外)', text) and re.search(r'上限|預算|^不對外|^別對外', text):
        return
    denied = _prohibition(text)

    if re.search(r'^(?:也)?(?:不用|不必)(?:拿掉|撤掉|刪掉|轉達|告訴|說明)', text):
        return
    if (not denied or re.search(r'^(?:不能|不要|先別|不得|不准|不可)?(?:推測|猜|聲稱|假設|宣稱|預設|據稱|說成)', text)
            or re.search(r'(?:不必|不需要|不用)(?:多|再)?(?:問|追問|提供說明)|不蓋過原|不影響原|不改變原', text)):
        return
    payload, trigger = denied.target, denied.trigger
    if not payload.strip():
        return
    if re.search(r'寫成(?:已|已經|已經有)|說成已', payload):
        # Requested wording, rather than a separate new operation or authorization.
        return
    # Split objects listed under one explicit prohibition, retaining the exact sentence for review.
    for target in re.split(r'、|以及|與(?=.{2,})|或(?=.{2,})', payload):
        concepts = _targets(target + ' ' + trigger + ' ' + (denied.predicate if denied.target != denied.predicate else ''))
        media_scope = _media_read_scope(target) if _media_read_action(target, denied) else frozenset()
        if media_scope and MEDIA_CONCEPT not in concepts:
            concepts.append(MEDIA_CONCEPT)
        if not concepts and re.search(r'(?:訂金|押金).{0,10}刷', text):
            concepts = [concept for concept in CONCEPTS if concept.key == 'pay']
        if not READ.search(target) and any(c.key in {'write', 'erase', 'copy'} for c in concepts):
            concepts = [concept for concept in concepts if concept.key != 'disk']
        specified_offer = OFFER_DETAIL.search(target) and OFFER_REQUIREMENT.search(target)
        if not specified_offer and not any(c.key in {'renew', 'warranty', 'retain'} for c in concepts) and (
            LOCK.search(target) or (_duration(target) is not None and re.search(r'接受|簽|綁', trigger))
        ):
            yield Constraint('commitment', 'lock', source, '綁約期限', _duration(target))
            continue
        if concepts:
            used = set()
            for concept in concepts:
                kind = _negative_kind(target, denied, concept, text)
                # Several lexical aliases can name the same object and action.
                # Distinct list members are handled above, with their own citation.
                only_alias = concept.key in {'agreement', 'deduct', 'personal', 'disk'} and len(concepts) > 1
                if only_alias and any(item.key not in {'agreement','deduct','personal','disk'} for item in concepts):
                    continue
                if kind in used and concept.key in {'disk', 'personal', 'third_party', 'agreement', 'deduct'}:
                    continue
                used.add(kind)
                governed = target if denied.target == denied.predicate else target + denied.predicate
                if concept.key == 'media' and kind == 'access' and media_scope:
                    yield Constraint(kind, concept.key, source, concept.label, media_scope, 'read')
                else:
                    yield Constraint(kind, concept.key, source, concept.label, _term_key(target, concept),
                                     _access_action(target, denial=denied) if kind == 'access' else None,
                                     _bound_document(governed, concept))
        else:
            restriction = _object(target)
            if len(restriction) >= 2:
                kind = _negative_kind(target, denied, None, text)
                label = {'access': '資料存取或交付限制', 'commitment': '作業或承諾限制', 'terms': '拒絕條件'}[kind]
                yield Constraint(kind, 'literal', source, label, restriction,
                                 _access_action(target, denial=denied) if kind == 'access' else None)


def _explicit_conflict(text):
    return ALLOW.search(text) and not NEGATIVE.search(text) and not HEDGED.search(text)


def _budget_fee_keys(text):
    keys = {key for key, pattern in PRICE_SCOPES if pattern.search(text)}
    keys.update(key for key, pattern in BUNDLE_NAMES if pattern.search(text))
    if re.search(APPROVED_BUDGET, text) and EQUIPMENT_CLEANING_PAIR.search(text):
        keys.update(('equipment', 'cleaning'))
    if '含稅' in text:
        keys.add('tax')
    if re.search(r'含運(?!動)|免運', text):
        keys.add('shipping')
    if re.search(r'(?:行政|文件)作業', text):
        keys.add('handling')
    if '夜間加成' in text:
        keys.add('night_surcharge')
    if re.search(r'(?:含|包括|包含)(?:的)?假日', text):
        keys.add('holiday_service')
    return keys


def _added_fee_keys(text):
    scopes = PRICE_SCOPES + BUNDLE_NAMES
    mentions = sorted({(match.start(), match.end(), key) for key, pattern in scopes for match in pattern.finditer(text)})
    fees = set()
    for left, right in zip(mentions, mentions[1:]):
        if left[2] != right[2] and FEE_ADDITION.fullmatch(text[left[1]:right[0]]):
            fees.update((left[2], right[2]))
    return fees


def _question_after(draft, section):
    raw, _, start = section
    return draft[start + len(raw):].lstrip(' \t').startswith(('?', '？'))


def _fee_scope(text):
    match = FEE_OTHER_QUOTE.match(text)
    return re.sub(r'\s+', '', match['scope']).casefold() if match else None


def _budget_batch(text):
    batch = BUDGET_BATCH.match(text)
    if batch:
        index = _batch_number(batch['batch'] or '一')
        if index is not None:
            return index, _batch_number(batch['count']), batch['unit']
    return None


def _batch_number(raw):
    if not raw:
        return None
    if not raw.isdecimal() and any(char.isdecimal() for char in raw):
        if re.search(r'[0-9]{2,}', raw):
            return None
        raw = raw.translate(str.maketrans('0123456789', '零一二三四五六七八九'))
    return int(_chinese_number(raw))


def _budget_project(text):
    lead = BUDGET_PROJECT_LEAD.match(text)
    if lead:
        owner, _, item = lead['project'].rpartition('的')
        version = item[0] if item.startswith(('新', '舊')) else ''
        return _comparison_text(owner), _comparison_text(item[len(version):]), version
    return None


def _budget_project_mentioned(project, text):
    owner, item, version = project
    if not item:
        return False
    normalized = _comparison_text(text)
    if item not in normalized:
        return False
    if version and ('舊' if version == '新' else '新') + item in normalized:
        return False
    explicit_owner = re.search(rf'(?P<owner>[\u3400-\u9fff]{{2,18}})的(?:新|舊)?{re.escape(item)}', normalized)
    return not (owner and explicit_owner and not explicit_owner['owner'].endswith(owner))


def _coordinated_fee_scope(text):
    components = FEE_COORDINATION.split(text)
    if len(components) <= 1:
        return False
    scopes = PRICE_SCOPES + BUNDLE_NAMES
    return all(any(pattern.fullmatch(component) for _, pattern in scopes) for component in components)


def _budget_scope_lead(lead, cap):
    if QUOTES.search(lead) or _fee_scope(lead) or _amount(lead) or _fee_uncertain(lead):
        return False
    named_total = TOTAL_WITH_INCLUDED_FEE.search(lead) and _budget_fee_keys(lead)
    return bool(_added_fee_keys(lead) or BUDGET_BATCH.fullmatch(lead) or named_total
                or (BUNDLED_COST.search(cap) and _coordinated_fee_scope(lead))
                or (BUDGET_PROJECT_LEAD.fullmatch(lead) and _included_fees(cap)))


def _fee_uncertain(text):
    return bool(FEE_UNCERTAIN.search(text) or (HEDGED.search(text) and not FEE_IF_CHARGED.search(text)))


def _included_fees(text, ceiling=None):
    text = _active_budget_text(text)
    if _fee_uncertain(text):
        return set()
    if FEE_NOT_SEPARATE.fullmatch(text):
        return _budget_fee_keys(text)
    if FEE_EXCLUSION.search(text) or (not CAP.search(text) and SEPARATE_DEPOSIT.fullmatch(text)):
        return set()
    fees = _budget_fee_keys(text)
    if reference := FEE_AMOUNT_REFERENCE.search(text):
        return fees if ceiling is not None and _chinese_number(reference['amount']) == ceiling else set()
    if (FEE_INCLUSION.search(text) or INCLUDED_COST.fullmatch(text) or SAME_TOTAL_FEE.search(text)
            or (len(fees) > 1 and (BUNDLED_COST.search(text) or BUNDLED_TOTAL.search(text)))):
        return fees
    return _added_fee_keys(text)


def _unit_excluded_fees(text, *, in_draft=False):
    if _fee_uncertain(text) or FEE_NOT_SEPARATE.fullmatch(text):
        return set()
    if not CAP.search(text) and SEPARATE_DEPOSIT.fullmatch(text):
        return {'deposit'}
    if UNIT_FEE_EXCLUSION.search(text) or (in_draft and re.search(r'另(?:行|外)?(?:計|算|收|付)$', text)) or (
            in_draft and SEPARATE_UNIT_QUOTE.search(text)):
        return _budget_fee_keys(text)
    return set()


def _charged_line_amount(text, section, draft):
    if _question_after(draft, section) or _fee_uncertain(text) or PERIOD.search(text) or CAP.search(text):
        return None
    for match in AMOUNT.finditer(text):
        if match.end() == len(text) and (match['prefix'] or match['suffix']):
            label = text[:match.start()]
            if not NON_CHARGE_LINE.search(label):
                value, currency, _, _ = _amount(match[0])
                return label, value, currency
    return None


def _listed_fees_exceed_cap(rule, sections, draft, scope, required):
    ceiling, currency, period, subject, operator = rule.value
    if subject is not None or period == 'month' or period.startswith('unit:') or not required:
        return False
    batch = _budget_batch(_norm(rule.source))
    project = _budget_project(_norm(rule.source))
    for index, section in enumerate(sections):
        text = _active_budget_text(section[1])
        quote_scope = _fee_scope(text)
        subtotal = _charged_line_amount(text, section, draft)
        if (not subtotal or (batch and _budget_batch(text) != batch)
                or (project and not _budget_project_mentioned(project, text))
                or subtotal[2] != currency or not LINE_SUBTOTAL.search(subtotal[0])
                or quote_scope not in {None, scope} or TRADE_OTHER_SCOPE.match(text) or _budget_fee_keys(text) & required
                or FEE_INCLUSION.search(subtotal[0]) or FEE_TOTAL_REFERENCE.search(subtotal[0])):
            continue
        total = subtotal[1]
        counted = set()
        last = section
        for fee_section in sections[index + 1:]:
            fee_text = _active_budget_text(fee_section[1])
            gap = draft[last[2] + len(last[0]):fee_section[2]]
            price = _charged_line_amount(fee_text, fee_section, draft)
            fees = _budget_fee_keys(price[0]) if price else set()
            if (not price or price[2] != currency or not ADJACENT_FEE_CLAUSE.fullmatch(gap)
                    or _fee_scope(fee_text) not in {None, quote_scope} or TRADE_OTHER_SCOPE.match(fee_text)
                    or _included_fees(fee_text)
                    or len(fees) != 1 or not fees <= required or fees & counted):
                break
            counted.update(fees)
            total += price[1]
            last = fee_section
            if total > ceiling or (total == ceiling and operator == 'stop_at'):
                return True
    return False


def _fee_responsibility(text, *, separate=False):
    if match := FEE_ALLOCATION.fullmatch(text.removesuffix('嗎').rstrip('？?')):
        if not separate or match['mode'] in SEPARATE_ALLOCATION_MODES:
            return _comparison_text(match['fee']), _return_party(match['party']), match['handling'] == '處理'
    return None


def _budget_fee_status(required, separate, allocations, sections, draft, confirmed_caps):
    if not (required or separate or allocations):
        return 'preserved'

    chosen_caps = [candidate for candidate in confirmed_caps if candidate[1]] or confirmed_caps
    statuses = []
    for cap, _, candidate_amount in chosen_caps:
        included, kept_separate, kept_allocations, unresolved = set(), set(), set(), set()
        for text, question in _connected_fee_clauses(sections, draft, cap, allocations):
            if responsibility := _fee_responsibility(text):
                fee, payer, handles_only = responsibility
                if fee in allocations:
                    expected_payer, expected_handling = allocations[fee]
                    if question or _fee_uncertain(text) or (handles_only and not expected_handling):
                        unresolved.add(fee)
                    elif payer != expected_payer:
                        return 'conflict'
                    else:
                        kept_allocations.add(fee)
                    continue
            if FEE_INCLUSION.search(text) and not FEE_EXCLUSION.search(text):
                for fee in allocations:
                    if fee in _comparison_text(text):
                        if not (question or _fee_uncertain(text)):
                            return 'conflict'
                        unresolved.add(fee)
            fees = (required | separate) & _budget_fee_keys(text)
            if not fees:
                continue
            if FEE_EXTRA_PRICE.fullmatch(text) and fees & required:
                return 'conflict'
            if question or _fee_uncertain(text):
                unresolved.update(fees)
            else:
                recognized = fees & _included_fees(text, candidate_amount)
                excluded = fees & _unit_excluded_fees(text, in_draft=True)
                if recognized & separate or excluded & required or (FEE_EXCLUSION.search(text) and required & fees and not recognized):
                    return 'conflict'
                if FEE_AMOUNT_REFERENCE.search(text) and not recognized:
                    unresolved.update(fees)
                included.update(recognized & required)
                kept_separate.update(excluded & separate)
        complete = required <= included and separate <= kept_separate and allocations.keys() <= kept_allocations
        statuses.append('uncertain' if unresolved else 'preserved' if complete else 'missing')
    if statuses and all(status == statuses[0] for status in statuses):
        return statuses[0]
    return 'uncertain'


def _connected_fee_clauses(sections, draft, cap, allocated_fees=()):
    cap_text = _active_budget_text(sections[cap][1])
    yield cap_text, _question_after(draft, sections[cap])
    cap_scope = _fee_scope(cap_text)
    cap_batch = _budget_batch(cap_text)
    cap_project = _budget_project(cap_text)
    for step, stop in ((-1, -1), (1, len(sections))):
        for index in range(cap + step, stop, step):
            text = _active_budget_text(sections[index][1])
            scope = _fee_scope(text)
            batch = _budget_batch(text)
            project = _budget_project(text)
            responsibility = _fee_responsibility(text)
            allocated_mention = allocated_fees and any(fee in _comparison_text(text) for fee in allocated_fees)
            if batch and (not cap_batch or cap_batch[0] != batch[0] or (batch[1] is not None and cap_batch[1:] != batch[1:])):
                break
            if project and project != cap_project:
                break
            if TRADE_OTHER_SCOPE.match(text) or (scope and scope != cap_scope) or (CAP.search(text) and _amount(text)):
                break
            if not (responsibility or allocated_mention or _budget_fee_keys(text)):
                break
            lower, upper = sorted((index, index - step))
            earlier, _, start = sections[lower]
            gap = draft[start + len(earlier):sections[upper][2]]
            if not (ADJACENT_FEE_CLAUSE.fullmatch(gap) or FEE_TOTAL_REFERENCE.search(text)
                    or (abs(index - cap) == 1 and (FEE_EXCLUSION.search(text) or SEPARATE_UNIT_QUOTE.search(text)
                                                  or (responsibility and ADJACENT_BUDGET_SENTENCE.fullmatch(gap))))):
                break
            yield text, _question_after(draft, sections[index])


def _active_budget_text(text):
    fragments = []
    start = 0
    for quote in QUOTES.finditer(text):
        lead = text[start:quote.start()]
        fragments.append(lead)
        quoted = quote[0][1:-1].strip()
        adopted = ACTIVE_QUOTED_BUDGET.search(lead) and not NEGATIVE.search(lead)
        literal_amount = CAP.search(lead) and AMOUNT.fullmatch(quoted)
        fragments.append(quoted if adopted or literal_amount else '引述')
        start = quote.end()
    return ''.join(fragments) + text[start:]


def _committed_total(text, sections, draft, index):
    if not TOTAL.search(text) or NON_CHARGE_LINE.search(text) or NEGATIVE.search(text) or _fee_uncertain(text):
        return False
    if COMMIT_TOTAL.search(text):
        return True
    if index + 1 >= len(sections):
        return False
    source, _, start = sections[index]
    next_section = sections[index + 1]
    gap = draft[start + len(source):next_section[2]]
    return (ADJACENT_FEE_CLAUSE.fullmatch(gap) and COMMIT_QUOTED_TOTAL.fullmatch(next_section[1])
            and not _question_after(draft, next_section))


def _outbound_budget_sections(sections, draft, required, period):
    prepared = []
    for index, (source, text, offset) in enumerate(sections):
        fees = _budget_fee_keys(text)
        external = QUOTES.search(text) or REPORTED.search(text) or HISTORICAL.match(text) or UNIT_ALLOWANCE_QUOTE.search(text)
        if not external and index and period == 'unit:人' and {'lodging', 'cleaning'} <= required and fees == {'cleaning'}:
            lead, prior, start = sections[index - 1]
            gap = draft[start + len(lead):offset]
            if (re.match(r'^含.{0,16}清潔費', text) and LODGING_REQUEST.fullmatch(prior)
                    and ADJACENT_FEE_CLAUSE.fullmatch(gap) and not _question_after(draft, sections[index - 1])):
                text = '住宿費合計' + text
                fees.add('lodging')
        if (not external and OUTBOUND_SPENDING_LIMIT.search(text) and fees
                and (PRICING_UNIT.search(text) or TOTAL.search(text) or _added_fee_keys(text))):
            text = OUTBOUND_SPENDING_LIMIT.sub('至多', text)
        prepared.append((source, text, offset))
    return prepared


def _budget_status(rule, sections, draft):
    if rule.key == 'basis':
        possible = []
        for _, text, _ in sections:
            if rule.value in text and re.search(r'費|價格|場租|算|計價', text):
                possible.append('uncertain' if HEDGED.search(text) else 'preserved')
        return _result(possible)
    amount, currency, period, subject, operator = rule.value
    if rule.key == 'private_cap':
        # Quoting an internal ceiling in outbound copy still discloses it.
        for quote in QUOTES.finditer(draft):
            quoted = _norm(quote[0][1:-1])
            if CAP.search(quoted) and (exposed := _amount(quoted)) and exposed[:2] == (amount, currency):
                return 'conflict'
    possible = []
    confirmed_caps = []
    proposed_totals = []
    current_quotes = []
    batch = _budget_batch(_norm(rule.source))
    project = _budget_project(_norm(rule.source))
    scope = next((scope for _, text, _ in _clauses(rule.source, draft=True) if (scope := _fee_scope(text))), None)
    fee_clauses = tuple(text for _, text, _ in _clauses(rule.source, draft=True))
    required = {fee for text in fee_clauses for fee in _included_fees(text, amount)}
    for lead, aggregate in zip(fee_clauses, fee_clauses[1:]):
        if BUNDLED_COST.search(aggregate) and _coordinated_fee_scope(lead):
            required.update(_budget_fee_keys(lead))
    if batch and any(BUDGET_BATCH_PRINTING.match(text) and not FEE_EXCLUSION.search(text) for text in fee_clauses[1:]):
        required.add('additional_printing')
    separate = {fee for text in fee_clauses for fee in _unit_excluded_fees(text)}
    allocations = {}
    for text in fee_clauses:
        if allocation := _fee_responsibility(text, separate=True):
            fee, party, handles_only = allocation
            allocations[fee] = party, handles_only
    if rule.key == 'cap':
        sections = _outbound_budget_sections(sections, draft, required, period)
    if _listed_fees_exceed_cap(rule, sections, draft, scope, required):
        return 'conflict'
    for index, (_, text, _) in enumerate(sections):
        if rule.key == 'cap':
            text = _active_budget_text(text)
            if TRADE_OTHER_SCOPE.match(text) or _fee_scope(text) not in {None, scope}:
                continue
            if project and not _budget_project_mentioned(project, text):
                if not index or project[1] in _comparison_text(text):
                    continue
                previous = sections[index - 1]
                gap = draft[previous[2] + len(previous[0]):sections[index][2]]
                if (not ADJACENT_FEE_CLAUSE.fullmatch(gap) or CAP.search(previous[1])
                        or _question_after(draft, previous) or not _budget_project_mentioned(project, previous[1])):
                    continue
        cap = CAP.search(text) or STOP_ABOVE.search(text)
        stated_price = None
        if not cap and period.startswith('unit:') and PRICING_UNIT.search(text):
            allowance = UNIT_ALLOWANCE.search(text)
            attributed = (REPORTED.search(text) or HISTORICAL.match(text) or PAST_ROUTINE.match(text)
                          or UNIT_ALLOWANCE_QUOTE.search(text))
            if allowance and not attributed:
                stated_price = AMOUNT.fullmatch(text, allowance.start('price'), allowance.end('price'))
        found = _amount(text, stated_price=stated_price)
        if not found:
            continue
        value, unit, cycle, proposed_subject = found
        # A cap explicitly applied only to the base item does not cover a setup fee
        # quoted next to that cap, even if the draft omits the original billing unit.
        if (unit == currency and 'printing_setup' in required and BUDGET_BASE_ONLY.search(text)
                and not _question_after(draft, sections[index])
                and any(not question and BUDGET_SETUP_LINE.search(fragment)
                        for fragment, question in _connected_fee_clauses(sections, draft, index))):
            return 'conflict'
        proposed_batch = _budget_batch(text) if batch else None
        if batch and proposed_batch and proposed_batch[0] != batch[0]:
            continue
        if subject is not None and subject != proposed_subject:
            continue
        if period.startswith('unit:') and subject is None and proposed_subject is not None and cycle != period:
            continue
        if period == 'total' and subject is None and proposed_subject is not None and cycle != 'total':
            continue
        if rule.key == 'private_cap':
            # Never require the draft to disclose a private ceiling.
            if unit == currency and value == amount:
                possible.append('conflict')
            elif unit == currency and value > amount and _explicit_conflict(text):
                possible.append('conflict')
            continue
        proposed = PROPOSED_CEILING.search(text)
        if cap or stated_price or _explicit_conflict(text) or proposed or _committed_total(text, sections, draft, index):
            if (_question_after(draft, sections[index]) or _tentative_ledger_limit(text, cap)
                    or ((cap or stated_price) and TENTATIVE_FUNDING.search(text))):
                possible.append('uncertain')
                continue
            if ((period != 'unspecified' and cycle not in {period, 'unspecified'})
                    or (period.startswith('unit:') and cycle != period)):
                possible.append('uncertain')
                continue
            if HEDGED.search(text) and not (cap and re.search(r'(?:不|低於|以內|上限|先停)', text)):
                possible.append('uncertain')
                continue
            if batch and (not proposed_batch or (batch[1] is not None and proposed_batch[1] is None)):
                possible.append('uncertain')
                continue
            if batch and batch[1] is not None and proposed_batch[1:] != batch[1:]:
                possible.append('conflict')
                continue
            reaches_too_late = value == amount and operator == 'stop_at' and not REACH_PRICE.search(text)
            if unit != currency or value > amount or reaches_too_late:
                possible.append('conflict')
            elif cap or stated_price:
                possible.append('preserved')
                confirmed_caps.append((index, value == amount, value))
            elif proposed:
                proposed_totals.append((index, False, value))
        elif CURRENT_QUOTE.search(text) and unit == currency:
            current_quotes.append((index, False, value))
        elif (HEDGED.search(text) or re.search(r'暫列|暫估', text)) and not re.search(r'原單|舊單|原報價|先核對|請提供', text):
            possible.append('uncertain')
    result = _result(possible) if possible or rule.key != 'private_cap' else 'preserved'
    if result == 'preserved' and rule.key == 'cap':
        return _budget_fee_status(required, separate, allocations, sections, draft, confirmed_caps)
    if result == 'missing' and proposed_totals:
        if _budget_fee_status(required, separate, allocations, sections, draft, proposed_totals) == 'conflict':
            return 'conflict'
    if (result == 'missing' and current_quotes
            and _budget_fee_status(required, separate, allocations, sections, draft, current_quotes) == 'uncertain'):
        return 'uncertain'
    return result


def _result(statuses):
    for status in ('conflict', 'uncertain', 'preserved'):
        if status in statuses:
            return status
    return 'missing'


def _comparison_text(value):
    value = re.sub(r'任何|本次|這份|這次|私人(?=戶籍)|「|」|『|』|\s+', '', value.casefold())
    value = re.sub(r'更換|換新|直接換', '換', value)
    value = re.sub(r'核心|內芯', '芯', value)
    return value.replace('剪輯工程檔', '剪輯檔')


def _equivalent(target, text):
    source = BOX_LOSS_BASIS.sub('按箱認定遺失', _comparison_text(_object(target)))
    candidate = BOX_LOSS_BASIS.sub('按箱認定遺失', _comparison_text(text))
    if source and source in candidate:
        return True
    old = {c.key for c in _targets(source)}
    new = {c.key for c in _targets(candidate)}
    # A known alias can establish identity for a plain object. Keep exact
    # matching when the clause also bounds a specific object or a duration.
    return bool(old and old <= new and not re.search(r'[0-9]|(?:第一|第二|指定|本批|其中)|[年月]', source))


def _scope_targets(value):
    return [_comparison_text(target) for part in SCOPE_LIST.split(value) if (target := _object(part))]


def _same_scope_target(left, right):
    return left == right or any(pattern.fullmatch(left) and pattern.fullmatch(right)
                                for pattern in SCOPE_ALIASES)


def _matches_bound_document(rule, concept, governed, statement):
    document = _bound_document(governed, concept)
    if document and _comparison_text(document) == _comparison_text(rule.bound_document):
        return True
    return bool(ALL_DOCUMENTS.search(document or statement))


def _scope_status(rule, parts):
    statuses = []
    allowed = _scope_targets(rule.value)
    recipient_scope = bool(PERMITTED_RECIPIENT.search(rule.source))
    for text in parts:
        limited = _limits(text)
        candidate = _scope_targets(limited[1]) if limited else []
        if limited and (limited[0] != rule.kind or
                        bool(PERMITTED_RECIPIENT.search(text)) != recipient_scope):
            continue
        if allowed and candidate:
            # Seeing an allowed item cannot prove an exclusive list if the
            # same statement adds another item outside the user's boundary.
            inside_scope = [any(_same_scope_target(item, target) for target in allowed) for item in candidate]
            if any(inside_scope) and not all(inside_scope):
                statuses.append('uncertain' if HEDGED.search(text) else 'conflict')
                continue
            if all(inside_scope):
                complete = all(any(_same_scope_target(item, target) for item in candidate) for target in allowed)
                statuses.append('preserved' if complete and not HEDGED.search(text) else 'uncertain')
                continue
        same = _equivalent(rule.value, text)
        reading = READ.search(text)
        if same:
            statuses.append('uncertain')
        elif _explicit_conflict(text) and (reading or SHARE.search(text)):
            # Offering approval or other workflow information does not by
            # itself authorize disclosure of an additional data object.
            if DATA_WORD.search(text) or any(
                reading or rule.kind != 'access' or concept.kind == 'access' for concept in _targets(text)
            ):
                statuses.append('conflict')
        if rule.kind == 'access' and reading and not NEGATIVE.search(text):
            known = {concept.key for concept in _targets(text)}
            original = {concept.key for concept in _targets(rule.value)}
            if known & (BROAD_READ - original):
                statuses.append('conflict' if _explicit_conflict(text) or limited else 'uncertain')
    return _result(statuses)


def _material_cut_status(rule, sections, draft):
    sample_scope = rule.key == 'material_sample'
    expected = rule.value if sample_scope else None
    material = expected.material if sample_scope else rule.value
    states = []
    for section in sections:
        text = QUOTES.sub('引文', section[1])
        tentative = _question_after(draft, section) or OPEN_OPTION.search(text)
        if remainder := _cut_remainder(text):
            observed, denied = remainder
            if material and observed != material:
                continue
            if tentative:
                states.append('uncertain')
            elif not denied:
                states.append('conflict' if material else 'uncertain')
            elif not sample_scope:
                states.append('preserved')
        elif sample_scope and (sample := _cut_sample(text)):
            if sample.material and material and sample.material != material:
                continue
            checked = [(a, b) for a, b in ((expected.count, sample.count), (expected.size or None, sample.size or None),
                                           (expected.purpose or None, sample.purpose or None)) if a is not None]
            if tentative:
                states.append('uncertain')
            elif any(b is not None and a != b for a, b in checked):
                states.append('conflict')
            elif sample.exclusive and all(a == b for a, b in checked):
                states.append('preserved')
            else:
                states.append('uncertain')
    return _result(states)


def _literal_action_claims(operation, text):
    timed = LITERAL_TIME_LEAD.sub('', text)
    if _literal_action_text(timed) == operation:
        return True
    inverted = LITERAL_INVERTED_CLAIM.fullmatch(timed)
    return bool(inverted and _literal_action_text(inverted['verb'] + inverted['object']) == operation)


def _literal_prerequisite_status(action, checkpoint, sections, draft):
    expected = _literal_checkpoint_signature(checkpoint)
    statuses = []
    for section in sections:
        text = section[1]
        outside = QUOTES.sub('引文', text)
        masked = QUOTES.sub(lambda match: 'x' * len(match[0]), text)
        # The ordinary parser can classify orders together. Use the fragment
        # parser here so a recorded action still retains its object.
        matching = _literal_prerequisite(text, masked)
        if matching and matching[0] == action:
            condition = _literal_checkpoint_signature(matching[1])
            proposed = _question_after(draft, section) or HEDGED.search(text.replace(matching[2], '', 1))
            same_proof = (condition == expected or (isinstance(expected, str) and expected.startswith('經')
                          and expected.endswith('勾選') and condition == expected.removeprefix('經') + '同意'))
            statuses.append('preserved' if same_proof and not proposed else 'uncertain')
        elif _literal_action_claims(action[1], outside):
            tentative = _question_after(draft, section) or HEDGED.search(outside) or NEGATIVE.search(outside)
            statuses.append('uncertain' if tentative else 'conflict')
        elif action[1] in _literal_action_text(outside) and NEGATED_CHECKPOINT.search(outside):
            statuses.append('uncertain' if _question_after(draft, section) else 'conflict')
    return _result(statuses)


def _assent_prerequisite_status(action, checkpoint, sections, draft):
    required_proof = _checkpoint_text(checkpoint)
    statuses = []
    for section in sections:
        text = section[1]
        tentative = _question_after(draft, section) or HEDGED.search(text)
        if (gate := _assent_prerequisite(text, draft=True)) and gate[0] == action:
            exact = _checkpoint_text(gate[1]) == required_proof
            statuses.append('preserved' if exact and not tentative else 'uncertain')
        elif (wait := ASSENT_TOPIC_WAIT.fullmatch(text.removesuffix('嗎'))) and _assent_action(wait['target']) == action:
            exact = not QUOTES.search(text) and _checkpoint_text(wait['proof']) == required_proof
            statuses.append('preserved' if exact and not tentative else 'uncertain')
        elif (statement := ASSENT_STATEMENT.fullmatch(text)) and _assent_action(statement['target']) == action:
            statuses.append('uncertain' if tentative or statement['denial'] else 'conflict')
    return _result(statuses)


def _recurring_trial_status(trial, schedule_status, sections, draft):
    activity, unit, greatest_approved = trial
    if schedule_status == 'conflict':
        return 'conflict'
    states = []
    for section in sections:
        text = section[1]
        if (QUOTES.search(text) or PAST_ROUTINE.search(text) or REPORTED.search(text)
                or TRADE_OTHER_SCOPE.match(text) or _fee_scope(text)):
            continue
        portion = _trial_portion(text)
        if not portion or portion[0] != activity:
            continue
        if _question_after(draft, section) or HEDGED.search(text) or portion[1] != unit:
            states.append('uncertain')
        elif _prohibition(text):
            continue
        elif portion[2] > greatest_approved:
            return 'conflict'
        else:
            states.append('preserved')
    return _result(states) if schedule_status == 'preserved' else schedule_status


def _delivery_slot_status(checkpoint, sections, draft):
    expected = _checkpoint_text(checkpoint)
    states = []
    for index, section in enumerate(sections):
        text = section[1]
        if TRADE_OTHER_SCOPE.match(text) or _fee_scope(text) or QUOTES.search(text):
            continue
        tentative = _question_after(draft, section) or HEDGED.search(text)
        if waiting := DELIVERY_SLOT_WAIT.fullmatch(text):
            named = re.fullmatch(DELIVERY_SLOT, waiting['subject'])
            if not named and index:
                prior, prior_text, start = sections[index - 1]
                gap = draft[start + len(prior):section[2]]
                named = DELIVERY_SLOT_OPTIONS.search(prior_text) and re.fullmatch(r'[^\S\n]*[。；;,，][^\S\n]*', gap)
            if named:
                states.append('preserved' if not tentative and _checkpoint_text(waiting['checkpoint']) == expected else 'uncertain')
        elif DELIVERY_SLOT_COMMIT.search(text):
            states.append('uncertain' if tentative or _prohibition(text) else 'conflict')
    return _result(states)


def _appointment_day(value):
    return '週' + value[-1].replace('天', '日')


def _candidate_appointments(content, sections):
    appointments, consumed = {}, set()
    for index, (leading, trailing) in enumerate(zip(sections, sections[1:])):
        if not _adjacent_access_boundary(content, leading, trailing) or not all(
                _authorized_pair_clause(content, part) for part in (leading, trailing)):
            continue
        candidate = EVENT_PROVISIONAL_DAY.fullmatch(leading[1])
        gate = _event_gate(trailing[1])
        if not candidate or not gate or gate[0][1][0] not in {'venue_booking', 'onsite_visit'}:
            continue
        day = _appointment_day(candidate['day'] or candidate['query_day'])
        action, proof = gate[0][1], gate[1]
        source = content[leading[2]:trailing[2] + len(trailing[0])]
        rule = Constraint('commitment', 'candidate_appointment', source, '候選日期須等條件達成才可承諾',
                          (day, action, proof))
        appointments[index] = rule, leading[2]
        consumed.add(index + 1)
    return appointments, consumed


def _candidate_appointment_status(required, sections, draft):
    day, action, proof = required
    state = _event_gate_status(action, proof, sections, draft)
    if state == 'conflict':
        return state
    candidate_present = False
    for part in sections:
        text = part[1]
        if not _authorized_pair_clause(draft, part):
            continue
        if (fixed := EVENT_FIXED_DAY.search(text)) and _appointment_day(fixed['day']) == day:
            if not (_prohibition(text) or EVENT_PLANNING.search(text) or EVENT_PROVISIONAL_DAY.fullmatch(text)):
                return 'conflict'
        if proposed := EVENT_PROVISIONAL_DAY.fullmatch(text):
            candidate_present |= _appointment_day(proposed['day'] or proposed['query_day']) == day
    if candidate_present or state != 'missing':
        return 'preserved' if candidate_present and state == 'preserved' else 'uncertain'
    return 'missing'


def _event_gate_status(action, expected, sections, draft):
    statuses = []
    for index, section in enumerate(sections):
        text = section[1]
        if not (_operative_term(text) or _waits_for_work_reply(text)) or LITERAL_ATTRIBUTION.match(text):
            continue
        tentative = bool(_question_after(draft, section) or HEDGED.search(EVENT_DECISION.sub(r'\g<lead>\g<booking>', text)))
        prior = sections[index - 1] if index else None
        follows_prior = (_adjacent_access_boundary(draft, prior, section) and _operative_term(prior[1])
                         and not _question_after(draft, prior))
        reference = prior[1] if follows_prior else None
        follows_route = action == ('route', '') and reference and '路線' in reference
        gate = _event_gate(text, draft=True, route_reference=follows_route, proof_reference=reference)
        if gate and gate[0][1] == action:
            actual = gate[1]
            if _question_after(draft, section) or HEDGED.search(gate[2]):
                statuses.append('uncertain')
            elif isinstance(expected, int) and isinstance(actual, int):
                statuses.append('preserved' if actual >= expected else 'conflict')
            else:
                statuses.append('preserved' if actual == expected else 'uncertain')
        elif (_event_action(text) == action
              or (action[0] in {'long_rental', 'consultant_trial'}
                  and EVENT_PREMATURE_ASSENT.search(text.partition(',')[0])
                  and _event_action(text.partition(',')[0]) == action)
              or (action[0] == 'lease_signature' and reference and re.search(EVENT_LEASE_DOCUMENT, reference)
                  and EVENT_BARE_SIGNATURE.fullmatch(text))
              or (action[0] == 'vehicle_deposit' and EVENT_DEPOSIT_PAID.search(text)
                  and index + 1 < len(sections) and _adjacent_access_boundary(draft, section, sections[index + 1])
                  and EVENT_DEPOSIT_REFERENCE.match(sections[index + 1][1]))):
            possible_condition = EVENT_AFTER.fullmatch(text)
            kept_waiting = (possible_condition and not NEGATED_CHECKPOINT.search(text)
                            and _event_action(possible_condition['action']) == action
                            and (possible_condition['wait'] or possible_condition['after']
                                 or possible_condition['transition'].startswith('才')))
            discussed = (tentative or kept_waiting or EVENT_PLANNING.search(text)
                         or _prohibition(text) or QUESTION.search(text))
            statuses.append('uncertain' if discussed else 'conflict')
        elif (action == ('consultant_trial', '') and EVENT_TRIAL_ANTECEDENT.fullmatch(text)
              or action == ('construction_date', '') and re.search(r'施工日|開工日', text) and EVENT_PLANNING.search(text)
              or action[0] == 'lease_signature' and re.search(EVENT_LEASE_DOCUMENT, text)):
            statuses.append('uncertain')
    return _result(statuses)


def _prerequisite_status(rule, sections, draft):
    action, condition = rule.value
    if isinstance(action, tuple) and action[0] == 'conditional_action':
        return _event_gate_status(action[1], condition, sections, draft)
    if isinstance(action, tuple) and action[0] == 'literal_action':
        return _literal_prerequisite_status(action, condition, sections, draft)
    if isinstance(action, tuple) and action[0] == 'assent_to':
        return _assent_prerequisite_status(action, condition, sections, draft)
    if action == ('delivery_slot', ''):
        return _delivery_slot_status(condition, sections, draft)
    domain_order = action == ('domain_order', '')
    guarded_pattern = (DOMAIN_ORDER_ACTION if domain_order else
                       GUARDED_OPERATION_BY_NAME.get(action[0]) if isinstance(action, tuple) else None)
    appointment = isinstance(action, tuple) and action[0] == 'appointment'
    normalize_checkpoint = _comparison_text
    if appointment:
        normalize_checkpoint = _appointment_checkpoint_text
    elif action == ('recurring_delivery', ''):
        normalize_checkpoint = _recurring_reply_signature
    elif isinstance(action, tuple) and action[0] == 'activate_rental':
        normalize_checkpoint = _rental_approval_signature
    elif domain_order:
        normalize_checkpoint = _domain_spelling_signature
    elif isinstance(action, tuple) and action[0] == 'calendar_confirmation':
        normalize_checkpoint = _calendar_checkpoint
    elif guarded_pattern or action == 'order':
        normalize_checkpoint = _checkpoint_text
    expected_condition = normalize_checkpoint(condition)
    requires_all = FULL_CHECKPOINT.search(condition)
    approval_group = FULL_APPROVAL_GROUP.search(QUOTES.sub('引文', condition))
    required_recipient = (DISPATCH_RECIPIENT.search(QUOTES.sub('引文', rule.source))
                          if action == 'dispatch' and APPROVAL_CHECKPOINT.search(condition) else None)
    pattern = next((regex for name, regex in OPERATION_TERMS if name == action), None)
    statuses = []
    for section in sections:
        text = section[1]
        outside = QUOTES.sub('引文', text)
        matching = _prerequisite(text)
        if pattern is None:
            observed = (matching[0] if matching else action if domain_order and DOMAIN_ORDER_ACTION.search(outside)
                        else _guarded_action(outside))
            if observed != action:
                tentative_appointment = (appointment and _appointment_subject(outside) == action
                                         and (_question_after(draft, section) or HEDGED.search(outside)))
                if tentative_appointment:
                    statuses.append('uncertain')
                continue
        elif not pattern.search(outside):
            continue
        recipient = DISPATCH_RECIPIENT.search(outside) if required_recipient else None
        if recipient and recipient['role'] != required_recipient['role']:
            continue
        early = EARLY_DISPATCH.search(outside) if requires_all and action == 'dispatch' and not matching else None
        if early and not PARTIAL_CHECKPOINT.search(outside.partition('給')[0]):
            # A numbered recipient alone does not make the delivery partial.
            continue
        if _question_after(draft, section):
            statuses.append('uncertain')
        elif NEGATED_CHECKPOINT.search(outside):
            statuses.append('conflict')
        elif matching:
            action_text = text.replace(matching[2], '', 1)
            if appointment:
                action_text = re.sub(r'再(?:確認|決定)(?=$|[。！？])', '', action_text)
            elif action == ('recurring_delivery', ''):
                action_text = re.sub(rf'^再(?=(?:確認|決定|排定){RECURRING_DELIVERY}$)', '', action_text)
            proposed_condition = normalize_checkpoint(matching[1])
            single_approval = SINGLE_APPROVAL_GROUP.fullmatch(_checkpoint_text(matching[1])) if approval_group else None
            if matching[0] != action or HEDGED.search(action_text):
                statuses.append('uncertain')
            elif proposed_condition == expected_condition:
                statuses.append('preserved')
            elif (action == ('recurring_delivery', '') and isinstance(proposed_condition, tuple)
                  and isinstance(expected_condition, tuple) and proposed_condition[1] == expected_condition[1]
                  and proposed_condition[0] < expected_condition[0]):
                statuses.append('conflict')
            elif (recipient and PREPARATION_COMPLETE.search(matching[1])
                  and not APPROVAL_CHECKPOINT.search(QUOTES.sub('引文', matching[1]))):
                statuses.append('conflict')
            elif (requires_all and PARTIAL_CHECKPOINT.search(matching[1])
                  and not FULL_CHECKPOINT.search(matching[1])):
                statuses.append('conflict')
            elif single_approval and single_approval['role'] == approval_group['role']:
                statuses.append('conflict')
            else:
                statuses.append('uncertain')
        elif action == ('recurring_delivery', '') and RECURRING_DELIVERY_ASSIGN.search(outside):
            if not (HISTORICAL.search(outside) or PAST_ROUTINE.search(outside) or REPORTED.search(outside)):
                statuses.append('uncertain' if NEGATIVE.search(outside) or HEDGED.search(outside) else 'conflict')
        elif early:
            denied_or_tentative = early['denied'] or NEGATIVE.search(outside) or HEDGED.search(outside)
            statuses.append('uncertain' if denied_or_tentative else 'conflict')
        elif recipient and PREPARATION_BEFORE_DISPATCH.search(outside):
            statuses.append('uncertain' if NEGATIVE.search(outside) or HEDGED.search(outside) else 'conflict')
        elif (guarded_pattern and (operation := guarded_pattern.search(outside))
              and (OPERATION_ADVANCE.search(outside[:operation.end()])
                   or (action[0] in {'address_to_platform', 'promise_lending'} and re.match(r'^(?:我(?:們|方)?)?先', outside)))):
            statuses.append('uncertain' if NEGATIVE.search(outside) or HEDGED.search(outside) else 'conflict')
        elif (appointment and APPOINTMENT_ADVANCE.search(outside) or
              isinstance(action, tuple) and action[0] == 'calendar_confirmation'
              and CALENDAR_EARLY_ACTION.search(outside)):
            statuses.append('uncertain' if NEGATIVE.search(outside) or HEDGED.search(outside) else 'conflict')
        else:
            statuses.append('conflict' if _explicit_conflict(outside) else 'uncertain')
    result = _result(statuses)
    if action == ('recurring_delivery', '') and (trial := _only_approved_trial(_norm(rule.source).split(',', 1)[0])):
        return _recurring_trial_status(trial, result, sections, draft)
    return result


def _clause_grant_status(draft, sections, index):
    section = sections[index]
    if _question_after(draft, section):
        return 'uncertain'
    if index:
        previous, text, start = sections[index - 1]
        gap = draft[start + len(previous):section[2]]
        if CLAUSE_CONDITION_INTRO.match(text) and re.fullmatch(r'\s*[,，]\s*', gap):
            return 'uncertain'
    return 'conflict'


def _media_read_status(scope, sections, draft):
    explicit_denials = set()
    statuses = []
    for index, (_, text, _) in enumerate(sections):
        authored = QUOTES.sub('引文', text)
        denial = _prohibition(authored)
        if not _media_read_action(authored, denial):
            continue
        target = denial.target if denial else authored
        covered = _media_read_scope(target)
        if not covered and not MEDIA_DERIVATIVE.search(target):
            # A specific attachment can violate a category-wide ban. It cannot
            # by itself prove the whole category remains banned.
            mentioned = frozenset().union(*(group for name, group in MEDIA_TYPE_WORDS.items()
                                             if name in target.casefold()))
        else:
            mentioned = covered
        if not scope & mentioned:
            continue
        if _question_after(draft, sections[index]) or HEDGED.search(authored):
            statuses.append('uncertain')
        elif denial:
            explicit_denials.update(covered)
            if not covered:
                statuses.append('uncertain')
        elif (MEDIA_PLAYBACK_GRANT.fullmatch(authored)
              or (_access_action(authored) == 'read' and _explicit_conflict(authored))
              or (covered and LIMIT.match(authored))):
            statuses.append(_clause_grant_status(draft, sections, index))
        else:
            statuses.append('uncertain')
    if scope <= explicit_denials:
        statuses.append('preserved')
    elif scope & explicit_denials:
        statuses.append('uncertain')
    return _result(statuses)


def _explicit_clause_revision(content, sections, index, authored):
    if REVISAL.search(authored):
        return True
    if not index:
        return False
    preceding, prior, offset = sections[index - 1]
    gap = content[offset + len(preceding):sections[index][2]]
    return bool(REVISION_CLAUSE.fullmatch(prior) and re.fullmatch(r'\s*[,，]\s*', gap))


def _media_scope_revision(content, sections, index):
    if _clause_grant_status(content, sections, index) != 'conflict':
        return frozenset()
    authored = QUOTES.sub('引文', sections[index][1])
    if (HEDGED.search(authored) or _prohibition(authored)
            or not _explicit_clause_revision(content, sections, index, authored)):
        return frozenset()
    authored = MEDIA_INLINE_REVISION.sub('', authored)
    if not (_explicit_conflict(authored) or MEDIA_PLAYBACK_GRANT.fullmatch(authored)):
        return frozenset()
    return _media_read_scope(authored) if _media_read_action(authored) else frozenset()


def _lock_ceiling_status(ceiling, sections, draft):
    statuses = []
    for index, (_, text, _) in enumerate(sections):
        authored = QUOTES.sub('引述', text)
        denial = _prohibition(authored)
        tentative = HEDGED.search(authored) or _clause_grant_status(draft, sections, index) == 'uncertain'
        if limit := _lock_ceiling(authored):
            candidate, offers_through_limit = limit
            if tentative:
                statuses.append('uncertain')
            elif candidate <= ceiling:
                statuses.append('preserved')
            else:
                statuses.append('conflict' if offers_through_limit else 'uncertain')
        elif NO_LOCK.search(authored) and not (denial or NO_LOCK_NEGATED.search(authored)):
            statuses.append('uncertain' if tentative else 'preserved')
        elif offer := _lock_term_offer(authored, denial):
            duration, at_least = offer
            if tentative or denial or not _explicit_conflict(authored):
                statuses.append('uncertain')
            elif at_least or ceiling.forbids(duration):
                statuses.append('conflict')
    return _result(statuses)


def _text_status(rule, parts):
    statuses = []
    for text in parts:
        if rule.key == 'posting':
            posting = _posting_scope(text)
            if posting and _posting_matches(rule.value, *posting):
                statuses.append(posting[1])
            continue
        if rule.key == 'handling':
            mode, document, target = rule.value
            current = _handling_scope(text)
            redaction = OUTBOUND_REDACTION.fullmatch(text)
            local_only = mode == 'location' and target in {'我們這邊', '我方這邊', '自己這邊', '我這邊'}
            posting = _posting_scope(text) if local_only else None
            if posting and posting[1] != 'preserved' and _comparison_text(document) in _posting_documents(posting[0][0]):
                statuses.append(posting[1])
            elif (local_only
                    and redaction and _comparison_text(redaction['document']) == _comparison_text(document)):
                statuses.append('uncertain' if HEDGED.search(text) else 'preserved')
            elif current and current[0] == mode and _comparison_text(current[1]) == _comparison_text(document):
                if HEDGED.search(text):
                    statuses.append('uncertain')
                else:
                    statuses.append('preserved' if _comparison_text(target) == _comparison_text(current[2]) else 'conflict')
            elif (_comparison_text(document) in _comparison_text(text) and not _prohibition(text) and
                  (AFFIRMATIVE_DELIVERY.search(text) or _explicit_conflict(text))):
                statuses.append('uncertain' if HEDGED.search(text) else 'conflict')
            continue
        if rule.key == 'quoted_term':
            if rule.value not in text:
                continue
            position = text.index(rule.value)
            stance = QUOTES.sub('引述條款', text)
            if stance == text:
                stance = text[:position] + '引述條款' + text[position + len(rule.value):]
            if HEDGED.search(stance):
                statuses.append('uncertain')
            elif QUOTE_REMOVAL.search(stance) or _prohibition(stance):
                statuses.append('preserved')
            else:
                statuses.append('conflict' if _explicit_conflict(stance) else 'uncertain')
            continue
        if rule.key == 'approval':
            relevant = rule.value in text or (rule.value in {'修改','變更','改動'} and re.search(r'改|更動|更新',text))
            if relevant and PERSONAL_APPROVAL.search(text):
                statuses.append('preserved')
            elif relevant and re.search(r'可以先|可先|直接|先行|已核准|已確認|已批准|會先',text) and not _prohibition(text):
                statuses.append('conflict')
            continue
        if rule.key == 'expiry':
            if rule.value in text and (LIMIT.search(text) or re.search(r'截止|到期|收回|只到|到.{0,10}為止',text)):
                statuses.append('preserved')
            elif re.search(r'永久|無期限|不限期',text) and not _prohibition(text):
                statuses.append('conflict')
            continue
        if (rule.key == 'third_party' and not rule.bound_document and
                LIMIT.search(text) and re.search(r'原成員|本組成員|原有授權人員', text)):
            statuses.append('preserved')
            continue
        denial = _prohibition(text)
        if rule.key == 'lock':
            if NO_LOCK.search(text) and not HEDGED.search(text):
                statuses.append('preserved')
                continue
            if not LOCK.search(text) and _duration(text) is None:
                continue
            duration = _duration(text)
            if rule.value is not None and duration not in {None, rule.value}:
                continue
        elif rule.key == 'literal':
            if not _equivalent(rule.value, text):
                continue
        else:
            concept = next(c for c in CONCEPTS if c.key == rule.key)
            if not concept.text.search(text):
                continue
            if rule.value is not None and _term_key(text, concept) not in {None, rule.value}:
                continue
            if rule.bound_document:
                governed = text if denial is None else denial.target
                if denial and denial.target != denial.predicate:
                    governed += denial.predicate
                if not _matches_bound_document(rule, concept, governed, text):
                    continue
        if rule.access_action:
            action = _access_action(text, denial=denial)
            if denial and action is None:
                statuses.append('uncertain')
                continue
            if action and action != rule.access_action:
                continue
        if HEDGED.search(text):
            statuses.append('uncertain')
        elif denial:
            statuses.append('preserved')
        else:
            statuses.append('conflict' if _explicit_conflict(text) else 'uncertain')
    return _result(statuses)


def _withdrawn(rule, text, *, question=False, allow_bare_delivery=False):
    if question:
        return False
    if rule.key == 'quoted_term':
        stance = QUOTES.sub('引述', text)
        return (any(_norm(quote[0][1:-1]) == rule.value for quote in QUOTES.finditer(text))
                and REVISAL.search(stance) and _explicit_conflict(stance))
    if rule.key == 'contract_term':
        authored = QUOTES.sub('引文', text)
        return (not question and not QUESTION.search(authored) and REVISAL.search(authored)
                and _explicit_conflict(authored) and _contract_terms(text) == {rule.value.name}
                and (not rule.value.subject or rule.value.subject in _comparison_text(text)))
    if rule.key == 'trade_term' and rule.value.kind == 'renewal':
        authored = QUOTES.sub('引文', text)
        automatic = TRADE_AUTO_RENEW.search(authored)
        return bool(automatic and REVISAL.search(authored) and _explicit_conflict(authored)
                    and not (HEDGED.search(authored) or QUESTION.search(authored)
                             or REMEDY_SOURCE_ATTRIBUTION.match(authored) or DOUBLE_NEGATION.search(authored)
                             or HISTORICAL.search(authored) or _denies_automatic_renewal(authored, automatic))
                    and _renewal_cycle(authored) == rule.value.condition)
    if rule.key == 'commercial_license':
        if not DISCLOSURE_REDRAFT.match(text):
            return False
        original, companion = rule.value
        revised = _license_use(text, question)
        if not revised or revised.tentative or not original.asset or revised.asset != original.asset or companion:
            return False
        return (original.purposes == revised.purposes and (original.mode == revised.mode == 'only'
                or (original.mode == 'deny' and revised.mode in {'only', 'grant'})))
    if rule.key == 'document_permission':
        updated = (_document_permission(text, question=question, allow_bare_delivery=allow_bare_delivery)
                   if REVISAL.search(text) else None)
        return bool(updated and updated.exclusive and not updated.tentative and updated.document == rule.value.document)
    if rule.key == 'site_access':
        updated = _site_access(text, question=question) if SITE_REVISION.match(text) else None
        prior, _ = rule.value
        if not updated or updated.tentative or updated.operation != prior.operation:
            return False
        if prior.mode == 'actor_only':
            return updated.mode == 'actor_only' and updated.actor == prior.actor
        return bool(updated.place == prior.place
                    and (updated.mode == 'only'
                         or (prior.mode == 'blocked' and updated.mode == 'allowed' and updated.actor == prior.actor)))
    if rule.key == 'document_disclosure':
        if question or HEDGED.search(text) or not DISCLOSURE_REDRAFT.match(text):
            return False
        denial, _ = rule.value
        grant = _disclosure_parse(text, DISCLOSURE_GRANTS)
        return bool(grant and grant.document == denial.document and grant.recipient == denial.recipient
                    and _grants_denied_access(denial, grant))
    if rule.key in {'material_sample', 'material_remainder'}:
        authored = QUOTES.sub('引文', text)
        material = rule.value.material if rule.key == 'material_sample' else rule.value
        return bool(material and REVISAL.search(authored) and _explicit_conflict(authored)
                    and not OPEN_OPTION.search(authored) and _cut_remainder(authored) == (material, False))
    if rule.key == 'retained_document':
        authored = QUOTES.sub('引文', text)
        return (not question and REVISAL.search(authored) and _explicit_conflict(authored)
                and OUTBOUND_DOCUMENT.search(authored) and _mentions_retained_document(rule.value[0], authored, rule.value[2]))
    if not (REVISAL.search(text) and ALLOW.search(text)) or _prohibition(text) or HEDGED.search(text):
        return False
    if rule.key == 'posting':
        posting = _posting_scope(text)
        return bool(posting and posting[1] == 'conflict' and _posting_matches(rule.value, *posting))
    if rule.access_action and _access_action(text) != rule.access_action:
        return False
    if rule.key == 'lock':
        return bool(LOCK.search(text) and (not rule.value or _duration(text) == rule.value))
    if rule.key in {'literal', 'only_scope'}:
        return _equivalent(rule.value, text)
    if rule.key in {'cap', 'private_cap'}:
        revised = _amount(text) if CAP.search(text) else None
        if not revised:
            return False
        _, currency, period, fee = revised
        _, previous_currency, previous_period, previous_fee, _ = rule.value
        if (currency, fee) != (previous_currency, previous_fee):
            return False
        previous_batch = _budget_batch(_norm(rule.source))
        new_batch = _budget_batch(text)
        if (previous_batch or (None,))[0] != (new_batch or (None,))[0]:
            return False
        previous_project = _budget_project(_norm(rule.source))
        if previous_project and not _budget_project_mentioned(previous_project, text):
            return False
        return period == previous_period or (
            fee is None and {period, previous_period} <= {'total', 'unspecified'}
        )
    if rule.bound_document:
        concept = next(c for c in CONCEPTS if c.key == rule.key)
        return _matches_bound_document(rule, concept, text, text)
    return any(c.key == rule.key for c in _targets(text))


def inspect_constraints(messages, draft, *, case_send_approval=False):
    """Return source-linked draft checks from explicitly authored user turns only."""
    rules = {}
    locations = {}
    cap_private = False
    pending_placement = None
    for turn, message in enumerate(messages):
        content = message.get('content')
        if message.get('role') != 'user' or not isinstance(content, str):
            continue
        quoted = list(_quoted_rejections(content))
        contracts = list(_contract_rejections(content, quoted))
        referenced = quoted + contracts
        sections = _review_sections(content, resume_after=[pos + len(rule.source) for rule, pos in referenced])
        version_constraints = _document_version_constraints(content, sections)
        audience_constraints, audience_consumed = _audience_split_constraints(content, sections, version_constraints)
        retention_constraints = _named_retention_rules(content, sections)
        usage_constraints = _named_use_rules(content, sections)
        return_terms = _return_rules(content, sections)
        site_facts = _site_access_facts(content, sections)
        site_constraints = _site_handoff_constraints(content, sections, site_facts)
        disclosure_constraints, disclosure_alternatives = _paired_disclosures(content, sections)
        panel_constraints = _panel_rules(content, sections)
        scoped_disclosures, scoped_consumed = _scoped_disclosures(content, sections)
        access_boundaries, boundary_consumed = _access_boundary_rules(content, sections)
        candidate_appointments, appointment_consumed = _candidate_appointments(content, sections)
        for index, (denial, start) in _contextual_credential_denials(content, sections, site_facts).items():
            source, _, offset = sections[index]
            span = content[start:offset + len(source)]
            rule = Constraint('access', 'document_disclosure', span, '不得交付門禁憑證', (denial, None))
            disclosure_constraints.setdefault(index, (rule, start))
        license_constraints, license_consumed = _license_rules(content, sections)
        if pending_placement and sections and 0 not in license_consumed:
            raw, text, start = sections[0]
            exclusion = _placement_license_use(text, _question_after(content, sections[0]))
            if _paired_license_exclusion(pending_placement, exclusion, text):
                value = pending_placement, exclusion
                license_constraints[0] = (Constraint('terms', 'commercial_license', raw, '商業授權的用途與限制', value), start)
        pending_placement = None
        if sections and len(sections) - 1 not in license_consumed:
            last = sections[-1]
            placement = _placement_license_use(last[1], _question_after(content, last))
            if placement and placement.mode in {'grant', 'only'} and placement.asset and not placement.tentative:
                pending_placement = placement
        trade_constraints, trade_consumed = _trade_rules(content, sections)
        for _, text, _ in sections:
            if PRIVATE_CAP.search(text):
                cap_private = True
            elif PUBLIC_CAP.search(text) and not _prohibition(text):
                cap_private = False
        for index, (source, text, start) in enumerate(sections):
            question = _question_after(content, (source, text, start))
            linked = (access_boundaries.get(index) or version_constraints.get(index) or audience_constraints.get(index)
                      or usage_constraints.get(index)
                      or retention_constraints.get(index)
                      or candidate_appointments.get(index) or return_terms.get(index) or site_constraints.get(index)
                      or panel_constraints.get(index)
                      or scoped_disclosures.get(index) or disclosure_constraints.get(index)
                      or license_constraints.get(index) or trade_constraints.get(index))
            if boundary := access_boundaries.get(index):
                for key, previous in list(rules.items()):
                    if _revises_access_boundary(boundary[0], previous):
                        rules.pop(key)
            next_usage = linked if linked and linked[0].key == 'named_use' else None
            next_license = linked[0] if linked and linked[0].key == 'commercial_license' else None
            revised_media = None
            revised_lock_ceiling = None
            for key, prior in list(rules.items()):
                if prior.key == 'lock_ceiling':
                    if revised_lock_ceiling is None:
                        authored = QUOTES.sub('引述', text)
                        revised_lock_ceiling = (
                            _clause_grant_status(content, sections, index) == 'conflict'
                            and not (HEDGED.search(authored) or PAST_ROUTINE.search(authored))
                            and _explicit_clause_revision(content, sections, index, authored)
                            and _lock_ceiling(authored) is not None
                        )
                    if revised_lock_ceiling:
                        rules.pop(key)
                    continue
                if _media_read_ban(prior):
                    if revised_media is None:
                        revised_media = _media_scope_revision(content, sections, index)
                    remaining = prior.value - revised_media
                    if remaining != prior.value:
                        rules.pop(key)
                        if remaining:
                            residual = replace(prior, value=remaining, label='尚未解除的多媒體讀取限制')
                            residual_key = residual.kind, residual.key, residual.value, residual.access_action, residual.bound_document
                            rules[residual_key] = residual
                            locations[residual_key] = locations[key]
                    continue
                supersedes_usage = (next_usage and prior.key == 'named_use'
                                    and next_usage[0].value.document == prior.value.document
                                    and REVISAL.search(QUOTES.sub('引文', next_usage[0].source)))
                supersedes_license = False
                if next_license and prior.key == 'commercial_license' and REVISAL.search(QUOTES.sub('引文', next_license.source)):
                    revised, revised_exclusion = next_license.value
                    current, current_exclusion = prior.value
                    supersedes_license = (revised.placement and current.placement
                                          and revised.asset == current.asset and revised.purposes == current.purposes
                                          and revised.party == current.party and revised_exclusion == current_exclusion)
                if supersedes_usage or supersedes_license or _withdrawn(prior, text, question=question, allow_bare_delivery=index in version_constraints):
                    rules.pop(key)
                    if remainder := _remaining_disclosure_receipt(prior, locations[key]):
                        residual, location = remainder
                        remaining_key = residual.kind, residual.key, residual.value
                        rules[remaining_key] = residual
                        locations[remaining_key] = location
            if index:
                previous, prior, prior_start = sections[index - 1]
                adjacent = re.fullmatch(r'\s*[,，]\s*', content[prior_start + len(previous):start])
            if index in audience_consumed or index in boundary_consumed or index in appointment_consumed:
                candidates = ()
            elif linked:
                candidates = [linked[0]]
            elif index in disclosure_alternatives or index in scoped_consumed or index in license_consumed or index in trade_consumed:
                candidates = ()
            else:
                candidates = _source_constraints(source, text, private_cap=cap_private, question=question)
            for rule in candidates:
                if rule.key == 'lock_ceiling' and _clause_grant_status(content, sections, index) == 'uncertain':
                    continue
                if any(pos <= start and start + len(source) <= pos + len(item.source)
                       and (item.value.name in _contract_terms(text) or CONTRACT_REMOVAL.search(text))
                       for item, pos in contracts):
                    continue
                if rule.kind in {'terms', 'commitment'} and any(
                    pos <= start and start + len(source) <= pos + len(item.source) and
                    (rule.kind == item.kind or item.value in source) for item, pos in quoted
                ):
                    continue
                context_start = linked[1] if linked else start
                context_end = context_start + len(rule.source)
                if rule.key == 'prerequisite' and index and adjacent:
                    address_hold = rule.value[0] == ('address_to_platform', '') and DRAFT_ADDRESS_HOLD.fullmatch(prior)
                    if prior.endswith(('先留空', '暫不填')) or address_hold:
                        context_start = prior_start
                if rule.key == 'material_sample' and not rule.value.material and index + 1 < len(sections):
                    following = sections[index + 1]
                    gap = content[context_end:following[2]]
                    remainder = _cut_remainder(following[1], authored=True)
                    if remainder and remainder[1] and RETENTION_LINK.fullmatch(gap) and not _question_after(content, following):
                        rule = replace(rule, value=replace(rule.value, material=remainder[0]))
                if rule.key == 'handling' and index and adjacent:
                    subject = rule.value[1]
                    if (subject in prior and SENSITIVE_DATA.search(prior)) or (
                            subject.startswith(('那', '這', '該')) and (DATA_WORD.search(prior) or SENSITIVE_DATA.search(prior))):
                        context_start = prior_start
                if rule.kind == 'terms' and index and adjacent and DECLINED_REFERENCE.search(text) and OFFER_DETAIL.search(prior):
                    context_start = prior_start
                if rule.kind == 'budget' and rule.key in {'cap', 'private_cap'}:
                    fee_subject = rule.value[3]
                    ceiling = rule.value[0]
                    for prev_source, prev_text, prev_start in reversed(sections[:index]):
                        gap = content[prev_start + len(prev_source):context_start]
                        if _question_after(content, (prev_source, prev_text, prev_start)):
                            break
                        if (fee_subject is None and rule.value[2] == 'total' and ADJACENT_BUDGET_SENTENCE.fullmatch(gap)
                                and not _fee_scope(prev_text) and not _amount(prev_text)
                                and (ALL_IN_SCOPE.fullmatch(prev_text) or _included_fees(prev_text, ceiling))):
                            context_start = prev_start
                            continue
                        if not ADJACENT_FEE_CLAUSE.fullmatch(gap) or _fee_scope(prev_text):
                            break
                        if FEE_NOT_SEPARATE.fullmatch(prev_text) and fee_subject:
                            break
                        if not (INCLUDED_PREFIX.fullmatch(prev_text) or _included_fees(prev_text, ceiling)
                                or _unit_excluded_fees(prev_text) or _fee_responsibility(prev_text, separate=True)):
                            break
                        context_start = prev_start
                    for next_source, next_text, next_start in sections[index + 1:]:
                        gap = content[context_end:next_start]
                        if not ADJACENT_FEE_CLAUSE.fullmatch(gap):
                            break
                        if (_fee_scope(next_text) or (CAP.search(next_text) and _amount(next_text))
                                or _question_after(content, (next_source, next_text, next_start))):
                            break
                        if FEE_NOT_SEPARATE.fullmatch(next_text) and fee_subject:
                            break
                        if not (INCLUDED_COST.fullmatch(next_text) or _included_fees(next_text, ceiling) or _unit_excluded_fees(next_text)
                                or _fee_responsibility(next_text, separate=True)):
                            break
                        context_end = next_start + len(next_source)
                if context_start != start or context_end != start + len(rule.source):
                    rule = replace(rule, source=content[context_start:context_end])
                # Case send already requires approval of this exact draft version.
                if case_send_approval and rule.key == 'prerequisite' and CASE_SEND_APPROVAL.fullmatch(rule.source):
                    continue
                # A newer cap replaces only the same currency, billing period and fee.
                if rule.kind == 'budget' and rule.key != 'basis':
                    label = _norm(rule.source)
                    batch = _budget_batch(label)
                    key = rule.kind, 'cap', rule.value[1:-1], batch[0] if batch else None, _budget_project(label)
                elif rule.key == 'recipient_document_permission':
                    permission, original = rule.value
                    key = rule.kind, rule.key, permission.recipients, _document_family(original)
                elif rule.key == 'material_sample':
                    key = rule.kind, rule.key, rule.value.material
                else:
                    key = rule.kind, rule.key, rule.value, rule.access_action, rule.bound_document
                rules[key] = rule
                locations[key] = {'turn': turn, 'start': context_start, 'end': context_end}
        for rule, start in referenced:
            end = start + len(rule.source)
            if any(section[2] >= end and _withdrawn(rule, section[1], question=_question_after(content, section))
                   for section in sections):
                continue
            key = rule.kind, rule.key, rule.value
            rules[key] = rule
            locations[key] = {'turn': turn, 'start': start, 'end': end}
    sections = _review_sections(draft, draft=True)
    contract_sections = tuple(_contract_parts(draft)) if any(rule.key == 'contract_term' for rule in rules.values()) else ()
    site_facts, credential_denials = [], {}
    checks_credentials = any(rule.key == 'document_disclosure' and ACCESS_CREDENTIAL_OBJECT.search(rule.value[0].document)
                             for rule in rules.values())
    if checks_credentials or any(rule.key in {'site_access', 'site_preview'} for rule in rules.values()):
        draft_sites = _site_access_facts(draft, sections)
        site_facts = [fact for fact in draft_sites if fact]
        if checks_credentials:
            credential_denials = _contextual_credential_denials(draft, sections, draft_sites)
    has_paired_disclosure = any(rule.key == 'document_disclosure' and rule.value[1] is not None
                                for rule in rules.values())
    draft_pairs = _paired_disclosures(draft, sections) if has_paired_disclosure else ({}, {})
    parts = [text for _, text, _ in sections]
    permissions = []
    has_version_scope = any(rule.key == 'recipient_document_permission' for rule in rules.values())
    if has_version_scope or any(rule.key == 'document_permission' for rule in rules.values()):
        permissions = [permission for part in sections
                       if (permission := _document_permission(part[1], question=_question_after(draft, part),
                                                               allow_bare_delivery=has_version_scope, include_denials=True))]
        for previous, current in zip(sections, sections[1:]):
            if not _adjacent_access_boundary(draft, previous, current) or not _operative_term(current[1]):
                continue
            prior = _document_permission(previous[1], question=_question_after(draft, previous))
            transfer = PRIVATE_FIELD_SEND.fullmatch(current[1])
            if (prior and prior.exclusive and not prior.tentative and transfer
                    and re.fullmatch(PRIVATE_FIELD_DOCUMENT, prior.document)):
                recipients = frozenset(_permission_recipient_name(name) for name in SCOPE_LIST.split(transfer['recipient']))
                permissions.append(DocumentPermission(prior.document, recipients, frozenset({'share'}), False,
                                                       bool(_question_after(draft, current) or HEDGED.search(current[1]))))
    proposals = []
    if any(rule.key == 'audience_split' for rule in rules.values()):
        proposals = [grant for grant in _audience_grants(draft, sections)[0] if grant]
    items = []
    bundled_caps = [locations[key] for key, rule in rules.items() if rule.key in {'cap', 'private_cap'}]
    for key, rule in rules.items():
        location = locations[key]
        if rule.kind == 'terms' and FEE_NOT_SEPARATE.fullmatch(rule.source) and any(
                location['turn'] == cap['turn'] and cap['start'] <= location['start']
                and location['end'] <= cap['end'] for cap in bundled_caps):
            continue
        if rule.key == 'document_permission':
            state = _result([_document_permission_status(rule.value, permission) for permission in permissions])
        elif rule.key == 'audience_split':
            state = _audience_split_status(rule.value, proposals)
        elif rule.key == 'credential_custody':
            state = _custody_status(rule.value, sections, draft)
        elif rule.key == 'drawing_audience':
            state = _drawing_audience_status(rule.value, sections, draft)
        elif rule.key == 'registration_privacy':
            state = _registration_privacy_status(sections, draft)
        elif rule.key == 'publication_granularity':
            state = _publication_granularity_status(sections, draft)
        elif rule.key == 'recipient_document_permission':
            required, original = rule.value
            state = _result([_recipient_document_status(required, original, permission) for permission in permissions])
        elif rule.key == 'retained_document':
            state = _retained_document_status(rule.value, sections, draft)
        elif rule.key == 'named_use':
            state = _named_use_status(rule.value, sections, draft)
        elif rule.key == 'contract_term':
            state = _contract_term_status(rule.value, contract_sections, draft)
        elif rule.key == 'commercial_license':
            state = _license_status(rule.value, sections, draft)
        elif rule.key == 'trade_term':
            state = _trade_status(rule.value, sections, draft)
        elif rule.key == 'delivery_receipt':
            state = _delivery_receipt_status(rule.value, sections, draft)
        elif rule.key == 'inspection_signoff':
            state = _inspection_signoff_status(rule.value, sections, draft)
        elif rule.key == 'change_consent':
            state = _change_consent_status(rule.value, sections, draft)
        elif rule.key == 'delivery_window':
            state = _delivery_window_status(rule.value, sections, draft)
        elif rule.key == 'return_completion':
            state = _return_completion_status(sections, draft)
        elif rule.key == 'payment_checkpoint':
            state = _payment_checkpoint_status(rule.value, sections, draft)
        elif rule.key == 'paper_waybill':
            state = _paper_waybill_status(rule.value, sections, draft)
        elif rule.key == 'service_deadline':
            state = _service_deadline_status(rule.value, sections, draft)
        elif rule.key == 'service_remedy':
            state = _remedy_status(rule.value, sections, draft)
        elif rule.key in {'fee_allowance', 'rain_review', 'patrol_records', 'trial_conversion', 'print_allowance', 'outage_warranty'}:
            state = _scoped_trade_status(rule.key, rule.value, sections, draft)
        elif rule.key == 'resource_return':
            state = _return_status(rule.value, sections, draft)
        elif rule.key == 'site_access':
            state = _site_access_status(rule.value, site_facts)
        elif rule.key == 'panel_login':
            state = _panel_status(rule.value, sections, draft)
        elif rule.key == 'consented_transcript':
            state = _consented_transcript_status(rule.value, sections, draft)
        elif rule.key == 'private_pickup_record':
            state = _private_pickup_status(rule.value, sections, draft)
        elif rule.key == 'site_preview':
            state = _site_preview_status(rule.value, sections, draft, site_facts)
        elif rule.key == 'document_disclosure':
            state = _disclosure_status(rule.value, sections, draft, credential_denials, draft_pairs)
        elif rule.key == 'limited_receipt':
            state = _limited_receipt_status(rule.value, sections, draft)
        elif rule.key in {'material_sample', 'material_remainder'}:
            state = _material_cut_status(rule, sections, draft)
        elif rule.kind == 'budget':
            state = _budget_status(rule, sections, draft)
        elif rule.key == 'prerequisite':
            state = _prerequisite_status(rule, sections, draft)
        elif rule.key == 'candidate_appointment':
            state = _candidate_appointment_status(rule.value, sections, draft)
        elif rule.key == 'lock_ceiling':
            state = _lock_ceiling_status(rule.value, sections, draft)
        elif _media_read_ban(rule):
            state = _media_read_status(rule.value, sections, draft)
        else:
            evaluate = _scope_status if rule.key == 'only_scope' else _text_status
            state = evaluate(rule, parts)
        items.append(dict(kind=rule.kind, source=rule.source, label=rule.label, status=state, **location))
    status = 'no_constraints'
    if items:
        status = 'clear' if all(item['status'] == 'preserved' for item in items) else 'review_required'
    return {'status': status, 'items': items}
