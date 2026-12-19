from backoffice.foundation.core import registry as r

M = __name__
r.setting(
    "demo.reset_hour",
    "示範站每天幾點重置資料（0–23 點）",
    type="int",
    default=4,
    group="示範站",
    min_value=0,
    max_value=23,
    help="只在 ENVIRONMENT=demo 生效。網站休眠時錯過的重置，會在下次開機時補做（資料超過 20 小時就重灌）。",
    module=M,
)
