# 柳桥社区电台联排服务

晚间联排使用合成整数单声道样值。录音席登记轨道和带原号的录音块。编排员按指定轨序和静音段校样、冻结发行。播出员和主持席分别领用公共成品，以本地拍位出声。值班员根据公共实播签存，交班人员可按素材原号核对块内位置与实际使用拍。

## 本地运行

使用 Python 3.11 及其标准库。下面两条命令从仓库根目录运行。控制台导出工程时提供 `check_project.py`。在没有控制台入口的源码副本中也可直接运行完整的 unittest 发现命令。

```text
python3 -B check_project.py
python3 -B -m unittest discover -s tests -t . -v
python3 -B -m tests.demo
```

演示从 `samples/evening.json` 录入素材，在独立临时目录启动四个 HTTP 服务和四本 SQLite 账簿，依次校样、冻结、装载、停编排端、实播、重开编排端、签存并查档。演示打印实际样值及原素材使用位置，并断言公共和耳返结果。

常驻运行时，先在项目内建 `.station` 目录，再分别在四个终端运行以下命令。服务只监听 `127.0.0.1`。库文件由服务初始化，重复启动保留已录数据。归档以只读方式打开其他账簿。样例仅由演示主动录入。

```text
mkdir -p .station
python3 -B -m station program --database .station/program.sqlite --port 8101
python3 -B -m station air --database .station/air.sqlite --port 8102 --program-url http://127.0.0.1:8101
python3 -B -m station monitor --database .station/monitor.sqlite --port 8103 --program-url http://127.0.0.1:8101
python3 -B -m station archive --database .station/archive.sqlite --port 8104 --program-db .station/program.sqlite --air-db .station/air.sqlite --monitor-db .station/monitor.sqlite
```

## JSON 接口

POST 发送 JSON 对象，成功返回 HTTP 200 与 JSON。标识符是 1 至 80 个字母、数字、连字符或下划线，取值区分大小写。`load_id` 是正整数。拍号是从 0 起可用的整数，拍范围与静音范围均含两端。存储支持至 SQLite 有符号整数上限前一拍。JSON 布尔值不能代替拍号或样值。播出样值是合成振幅单位。

| 服务 | 请求 | 字段或结果 |
| --- | --- | --- |
| 编排 | `POST /tracks` | `track`。返回已登记轨。 |
| 编排 | `POST /source-blocks` | `source_id`, `track`, `first_beat`, `samples`。返回 `block` 与 `receipt`。 |
| 编排 | `GET /source-blocks/{source_id}` | 读取固定的原声块。 |
| 编排 | `POST /arrangements` | `arrangement_id`, `revision_id`, `first_beat`, `last_beat`, `tracks`, `mutes`。每个静音段含 `track`, `first_beat`, `last_beat`。 |
| 编排 | `GET /arrangements/{revision_id}` | 读取指定修订。另存稿件时使用新的修订号。 |
| 编排 | `POST /proofs` | `revision_id`。返回有序 `beats` 或缺录清单。 |
| 编排 | `POST /releases` | `request_id`, `revision_id`。返回 `release_id`。 |
| 编排 | `GET /releases/{release_id}` | 读取发行号、修订号、拍范围及冻结成品。 |
| 编排 | `GET /releases/{release_id}/beats/{beat}` | 读取带发行号和拍范围的单拍成品。 |
| 公共 | `POST /air-loads` | `run_id`, `release_id`。返回本地装载的公共节目。 |
| 公共 | `POST /air-plays` | `run_id`, `beat`, `request_id`。返回实播首执。 |
| 公共 | `GET /air-runs/{run_id}` | 查询本地装载。末尾加 `/position` 查下一拍，加 `/receipts` 查有序首执。 |
| 耳返 | `POST /monitor-seats` | `seat_id`。返回已开设的普通席。 |
| 耳返 | `POST /monitor-loads` | `seat_id`, `release_id`, `beat`。返回 `load_id`。 |
| 耳返 | `POST /monitor-plays` | `seat_id`, `load_id`, `request_id`。返回实播首执。 |
| 耳返 | `GET /monitor-seats/{seat_id}/receipts` | 按入账顺序查该席实播。 |
| 耳返 | `GET /monitor-seats/{seat_id}/releases/{release_id}/position` | 查下一拍和本席增益除数。 |
| 归档 | `POST /closeouts` | `run_id`, `request_id`。返回 `report_id`。 |
| 归档 | `GET /reports/{report_id}` | 查已签场册的公共首执、耳返首执和实际素材用途。 |
| 归档 | `GET /reports/{report_id}/origins/{source_id}` | 查 `uses`，同一原声块可有多个使用位置。 |

每拍成品有 `beat`, `sample`, `origins`。出处按编排轨序记录 `source_id`, `track`, `beat`, `offset`，偏移从 0 起。零样值仍有出处。有意静音的分量从样值和出处中同时移除。覆盖齐全后按整数求和，再限幅到 −100 至 100。

公共场和耳返各自从发行首拍开始。耳返的拍位和增益按席及发行独立维护，重复装载保留既有状态。增益除数起始为 1，输入绝对值大于 70 时下一拍除数为 2，其余情况为 1。半增益向零取整，最后再限幅。播齐后 `next_beat` 为 `null`。

收录按素材原号复领。发行、公共实播、耳返实播、收场各有独立请求号空间。已提交请求同号同参复领，改参返回 409。发行号与场册号在各自空间中沿用对应请求号。一个公共场只能装载一份发行并签存一次。越拍、错席、轨拍重叠和未播齐收场返回 409，未知对象返回 404，格式错误返回 400。需要上游数据而编排端不可达时返回 503。HTTP 错误对象包含 `error`，缺样另带 `missing` 坐标。场册只包含签存时已入账且属于同一发行的耳返首执，随着后续实播保持原样。

## 同室试音接口

试音使用 `air` 和 `monitor` 两个现有服务。服务地址指明本站，`monitor` 对应本试音室的主持席。试音整数档与节目拍位、普通耳返增益独立。两台保留各自的 SQLite 库，试音台间使用 JSON HTTP。常驻启动时可在各台的 `STATION_SOUNDCHECK_PEER_URL` 环境变量传入对台服务地址。试音地址缺省的原启动方式继续支持普通业务。

在任一台上使用以下接口。`request_id` 在本站的试音许可中唯一，与普通请求号独立。`target` 是 −100 至 100 的 JSON 整数，布尔值不适用。表中列出成功的字段。

| 请求 | 入参 | 成功返回 |
| --- | --- | --- |
| `POST /soundcheck/permits` | `request_id`, `target` | 许可对象，包含 `request_id`, `target`。签发时本站实到档保持原值。 |
| `POST /soundcheck/apply` | `request_id`, `target` | 本站实改原执，包含 `request_id`, `receipt_id`, `previous`, `actual`。`receipt_id` 是本站内唯一的非空标识。 |
| `POST /soundcheck/reconcile` | `request_id` | 值班员在许可所属台核回对应实改原执。核回成功返回该原执。 |
| `GET /soundcheck` | 无 | `actual` 为本站实到档，`confirmed` 为供双方核定的确认档，`pending` 为本站尚待核回的许可对象或 `null`。 |
| `GET /soundcheck/permits/{request_id}` | 无 | 对应的 `permit` 对象及 `receipt`。未实改时 `receipt` 为 `null`。 |

查档只读，断联时也可查看本站档位及原执。已实改未核回的许可仍属待核，本站实到档与确认档此时可不同。值班员可在两台联通后办理核回。存在尚不能查明的结果，或核回欠对应实改证据时，返回 HTTP 202 并可用原号续办。只读查询、复领实改原执均不等于办理核回。兼容性未定的申请不得新增可兑现资格。已有一张待核许可时，另一张许可不能在同一台生效。已办同号同参仍可复领原件，即使当前状态已不满足首次办理资格。同号改参或确定的业务冲突返回 409，未知引用返回 404，字段无效返回 400。

例如两台确认档为 70 和 −50。公共台签出 95 后，即使申请回包丢失，耳返申请 15 也只能待核，申请 0 则可以获准。若分别实改到 95 和 0，公共先办时依次得到合值 20、45、95，耳返先办时依次得到 20、70、95。另一场从 70 和 −50 开始，耳返领到 0，实改已办却失答，公共申请 −70 仍待核。值班员核回耳返实到 0 的原执后，公共原号续办可获准。

## 试音运行与演练

`.pointwise-runtime.json` 的 `version` 为 1，`kind` 为 `api`。启动参数中的 `${POINTWISE_HOST}` 与 `${POINTWISE_PORT}` 由运行器注入，服务只监听环回地址。`GET /healthz` 返回四个服务的地址。`setup` 是准备命令的参数数组列表，`start`、`verify`、`demo` 各是一条参数数组。初始 `verify` 和 `demo` 走原有联排。功能交付时让 `verify` 同时跑原回归与试音请求链，让 `demo` 展示真实试音结果。

```text
python3 -B soundcheck_lab.py serve --port 8100
python3 -B soundcheck_lab.py smoke
python3 -B soundcheck_lab.py exercise
python3 -B soundcheck_lab.py verify
```

`smoke` 用原公共首播核对传输和重开设施。`exercise` 调用上表的试音接口，包含并行发证、签发失答、离线实改失答、核回及重开。初始工程只具备原联排业务，试音演练在功能接通后运行。`verify` 检查原回归和试音演练，断言未达预期退出非零。
