# 同席插接办理字段

办理台仍收 JSON。`POST /interrupt` 使用以下三种 `action`。表中的字段是该动作需要的请求字段。

| action | 字段 | 办理结果 |
| --- | --- | --- |
| `offer` | `request`, `original`, `waiting`, `tenure` | 登记回 `request` 和全台采用的 `policy` |
| `connect` | `request` | 实接首执含 `request`, `answer_seq`, `pause_seq` |
| `inspect` | `request` | 查单含 `request`, `policy`, `status`, `committed`, `answer_seq`, `pause_seq`, `resume_seq` |

`request` 是插接单号，`original` 和 `waiting` 分别用两位来电人的原来电号，`tenure` 使用现有席位任次。`policy` 为 `offer` 或 `connect`，分别表示登记成功时或实际接通时为候接来电保留首接。`status` 为 `offered`、`cancelled` 或 `connected`。`committed` 表示首接资格已排他生效或本单已由该资格成办。取消后为 false。`connected` 表示该单曾经实接，后续挂断仍可查实接原据。

`answer_seq` 是候接来电在本次插接中的实际首接序。`pause_seq` 和 `resume_seq` 是原来电实际暂停与接回的事件序。查单时没有相应事实的字段为 null。办理尚待核实时用 HTTP 202，核实实接后复领的 `connect` 首执字段保持原值。线路和班报仍可沿 `/call_state`、`/events`、`/close_shift` 和 `/report` 查验。

## 单席借线

开 `night` 班，P 席在第 2 秒实接 A，第 5 秒收 B，此时 B 是队首。A 同意等候，登记可提交 `{"action":"offer","request":"I1","original":"A","waiting":"B","tenure":1}`，其中任次用 P 实际取得的值。随后用 `{"action":"connect","request":"I1"}` 办理。B 实接时，A 原来电号与首接序仍可查，P 此时只通 B。

停办理台，第 7 秒让 B 从交换端按原 `/exit` 挂断。同一话机此时应接回 A。办理台恢复后可沿原 `/exit` 同号同参补报挂断，第 9 秒再结束 A。查单和班报中的事件须彼此对应。A 的实听区间为 `[2,5)` 和 `[7,9)`，B 的实听区间为 `[5,7)`，共 2 通、3 段、7 秒。若改为借线中 A 先挂断，B 照常听，B 之后挂断时 `resume_seq` 仍为空。

## 普通席归席

用同一组来电另开班。登记后先让空闲 Q 席归席，再办插接。若采用 `offer` 口径，Q 此时不能首接 B，P 办成时才暂停 A。若采用 `connect` 口径，Q 可先接 B，P 的实接返回 409，A 全程可听。在任何口径下，实接前 A 或 B 挂断均取消仍未办成的插接，另一通照原流程办理。

`check_interrupt_seed.py` 提供不办插接时的两条对照。`InterruptFixture.waiting_pair()` 建立 P 已接 A、B 排队的状态。夹具沿用 `Relay`，可在安装的交换路由上暂扣请求或丢弃回包。`stop_desk()` 可只停办理台，`reopen()` 可按同一数据库路径重开两端。