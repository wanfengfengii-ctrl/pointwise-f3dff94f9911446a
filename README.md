# 柳桥社区电台热线

接线员周芮负责晚间来电，陈立在接手前可通过席间私线了解来电缘由，许静在收班时按实际连线核对接听人和时长。服务记录逻辑音路和可听范围，使用合成来电与可控整数秒。办理端保存受理、值班、办理单和班报，交换端保存线路、占用、实接事件和实际结局。

## 运行

使用 Python 3.11 标准库，在项目根目录运行。

```sh
python3 -B check_project.py
python3 -B -m app demo samples/day.json
python3 -B -m app demo samples/empty.json
python3 -B -m app serve --directory state --hotline-port 8080 --switch-port 8081
```

控制台物化时提供 `check_project.py`。原 unittest 也可用 `python3 -B -m unittest discover -s tests -t . -v` 运行。演示默认创建本次运行专用的临时数据库。给演示传入 `--directory state` 可使用指定目录，重复运行已封存的同班样例会按原号复领报告。两端重开时复用 `hotline.sqlite3` 和 `switch.sqlite3`，初始化不重置业务记录或席务。

## 办理端 HTTP

所有路径接收 `POST` 和 JSON 对象，返回 JSON。标识为非空字符串，任次、事件序和秒为整数。显式调用 `/clock` 推进交换端时间，可同秒办理多笔业务。`/open` 的 `at` 为开班时间，`/incoming` 的 `at` 为登记的到达时间。二者均不得晚于当前业务秒，来电也不得早于开班。等待按首次受理序排列。

| 路径 | JSON 字段 | 结果 |
| --- | --- | --- |
| `/clock` | `at` | 当前业务秒，不可倒退 |
| `/open` | `shift, at` | 原班次和受理状态 |
| `/duty` | `shift, seat, action`，见下文 | 实际生效的席位任次 |
| `/duty_state` | `tenure` | 当前或历史任次 |
| `/incoming` | `shift, call, caller, at` | 原来电及等待、已接或结束状态 |
| `/waiting` | `shift` | 按序等待项 |
| `/call_state` | `call` | `intake` 登记和 `connection` 实际线路，尚无实际记录时线路为 null |
| `/consult` | `call, consult, target` | 开设私线的原办理单，`target` 为目标席当班任次 |
| `/decision` | `consult, target, decision` | 对应任次的 `accept` 或 `withdraw` 结局 |
| `/consult_state` | `consult` | `desk` 办理视图与 `actual` 私线，后者列出 `listeners` |
| `/transfer` | `call, consult, request` | `pending`、`connected` 或 `rejected` 的原单；只有 `connected` 有实接序 |
| `/receipt` | `request` | 查询交换端后复领原单，查不到实际结局时为 `pending` |
| `/reconcile` | `shift` | 核对本班待查原单 |
| `/exit` | `call, action, role`，见下文 | 原动作的实际影响和事件序 |
| `/events` | `shift` | 按实际交换事件序读取 |
| `/close_shift` | `shift, request` | 固定班报。未结清可用同号重办 |
| `/report` | `report` | 固定报告及逐段出处 |
| `/interrupt` | `action` 及字段见 INTERRUPT_API.md | 同席插接的登记、实接或查单 |

`/duty` 的 `on` 另传 `host, phone`，`away`、`back`、`off` 另传 `tenure`，`handover` 另传 `tenure, host`，在原话机产生新任次。开班后按席号查找在岗空席。暂停期间保留既有线路。正式线或私线仍占话机时不可交班。归席、实际释放话机和新来电都会触发补派。

同席插接的办理字段见 INTERRUPT_API.md。`serve` 可用 `--interrupt-policy connect` 改全台保留口径（默认 `offer`）。

`/exit` 以 `role=caller` 配 `caller` 结束该来电或放弃等待，以 `role=host` 配 `tenure` 退出正式参与，以 `role=consult` 配 `tenure, consult` 退出私线。已完成交接的原主持席可退出自身参与，接手席继续接听。真实来电人随后仍可挂断。原动作同参重领保持影响和事件序，异参冲突。

HTTP 400 表示参数错误，404 表示不存在，409 表示状态、身份或同号异参冲突，503 表示暂时无法取得服务结果。转接中可复领的承诺拒绝用 HTTP 200 携带 `status=rejected` 和 `reason`。失答时查询不生成成功首执。同号重投未完成转接会用保存的原参数继续投递，已经实接的单只复领原结果。

交换 HTTP 是独立的环回内部入口，办理端通过它执行派接、私线、实接、退出及原结局读取。例如 `/answer_call` 接受 `attempt, shift, call, caller, tenure, phone`，一个尝试号始终返回同一实际结果，忙回后的新尝试使用新号。外部来电脚本使用办理端入口。

## 实接复盘

第 2 秒甲由周芮首接。第 3 秒陈立归席并建立私线。第 4 秒乙、丙依次入队，乙重投仍在丙之前。第 5 秒陈立接手甲，周芮接答乙。第 6 秒仍有在办，封班被拒。第 7 秒乙挂断，丙在同秒首接并挂断。第 9 秒甲挂断，值班席退出。第 10 秒重办封班。

每段是按事件序配对的半开区间，整数时长为末秒减始秒。同秒也保留区间与原事件序。甲为 3 秒和 4 秒，乙为 2 秒，丙为 0 秒，共 3 通、4 段、9 秒。等待和私线不计正式时长。还存在等候、正式线或未核清的转接结局时不签报。异常时间线保留原记录，拒绝签出错误班报。封存结果连同主持任次、咨询号、起止事件序按原号领取。
