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
| 编排 | `GET /air-editions/{release_id}` | 读取公共装载可用的成品，已生效撤用的分量从首拍起已按原值重算。 |
| 编排 | `GET /withdrawal-level` | 读取撤用层，供公播端对账。 |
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

## 原声块撤用的接口约定

撤用由编排端受理。`POST /source-withdrawals` 接收 `request_id` 和 `source_id`，`GET /source-withdrawals/{request_id}` 查已登记申请。办理结果包含这两个字段及 `status`。`pending` 对应 202，`withdrawn` 对应 200，已判定无法等响的申请以 `rejected` 对应 409，并附 `blocked` 数组，每项含 `run_id` 和 `beat`。原号同参可续办，GET 可查回原终局。普通冲突及未知号沿用原 HTTP 错误对象。编排与公播沿用独立账簿及环回 HTTP，归档沿用只读核验。

核定以公播端同一截点的全部已装未播拍为准。含该块的拍去掉它后重新求和并限幅，有一拍变声就整笔拒绝并列出阻断的场和拍，原业务照旧。涉事办理待核时，允许对其新的发行、装载或首播返回 202。待核首播保持原待播拍，未成的新装载尚未开场。旧发行的首次装载若含无法等响去除的拍，返回 409。

未改动的公共拍沿用原首执。撤用影响的首次实播在原字段中保留 `release_id`、`beat` 和实际 `sample`，`origins` 依原轨序列实际余源，另含 `withdrawal_id`（生效申请号）及 `original_sample`（冻结样值）。同一首执可从实播请求、场首执列表和场册查回。按原块查 `uses` 仍给出实际公播的原位置。收场沿用原请求和报告入口，并核实公播截点与上述实际出处。

## 双场录音样例

在拍 1、2 录入 A 轨原块 `a` 的 `[-30,30]`，以及 B 轨原块 `b` 的 `[80,120]`。双轨发行 `rel` 的公播值为 `[50,100]`。只把 `rel` 装入 r、s，r 首播第 1 拍后申请撤用 a，阻断项是 s 的第 1 拍。s 也播过第 1 拍后用新号申请，r、s 的第 2 拍均应播 100 且只列 b，两册各只有第 1 拍列为 a 的用途。撤用完成后，新场装 `rel` 会因第 1 拍拒绝。预先冻结的 `rel-saturated` 只含双轨的第 2 拍，可等响装成新场。仅使用 B 轨的发行不涉及 a。

`python3 -B -m tests.withdrawal_rehearsal` 用这份录音跑通普通装载、公播和签册，并在回包延迟时查出两个场各自的拍位。可从该模块复用 `prepare_withdrawal_recordings` 录入样例，或用 `intercept_http` 对指定环回服务的一次请求在处理前暂停，或者在处理后暂停回包。夹具用 `wait()` 确认到达，用 `release()` 放行，回包也可用 `drop()` 丢弃。控制台继续以 `.pointwise-runtime.json` 的 `verify` 和 `demo` 运行回归和演示。
