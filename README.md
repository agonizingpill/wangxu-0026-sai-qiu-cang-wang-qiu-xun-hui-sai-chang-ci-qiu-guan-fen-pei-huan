# 赛球仓 · 网球巡回赛场次球罐分配

湾线区域巡回赛在三块教学赛场排班，由球仓管理员与场边裁判配合。仓库曾把破封球罐与已抽样球误发给下一场，比赛条件改变后缺少回弹记录，换球手记也常填错场次。项目跟踪球罐及未开封证据、批次实测、场次逐盘领用和现场换球链。回弹要求为演示赛事内部范围，样例均为合成数据。

| 角色 | 操作 |
|---|---|
| operator | 录入库存封条证据和抽样数据、排场、算批次回弹、登记开罐和换球事件 |
| admin | 新增批次和序号罐、签逐盘领用或同盘换球 |
| viewer | 查罐和批次证据、回弹结果与场次消费链 |

## 当班剧本

1. 08:40 记录 `BL-ROUND` 的三只破封抽样罐，共 27 条 254 cm 高度落球观察。
2. 08:49 仓管确认 `CAN-101`、`CAN-102` 原厂罐封，保留独立未开罐记录。
3. 09:00 给 `BAY-01` 安排三盘赛，代表性开罐时长 60 分钟，相对湿度 55%。
4. 09:05 运行同批次高斯过程估计，核对预测区间在内部 135–151 cm 范围内。
5. 09:10 主管按第一盘签发 `CAN-101`，无对应原厂封证的 `CAN-103` 被拒领。
6. 09:12 场上裁判确认罐封 `F-101`，登记本场开封。
7. 09:25 球沾水，主裁登记事件。主管用未开罐证据把 `CAN-102` 发到同场同盘。
8. 09:30 签收替补罐封 `F-102`，耗用链保留原罐、替补罐与赛事归属。

seed 预置三场地、三批号、罐封证书以及正常和塌软两组回弹校样。场次、见证和更换由 API 写入。

## 补测单（每班两次落球）

实验室每班只能做两次落球，因此每个班次只接受一张活跃补测单（`lab_sampling_requests` 上的排他约束），单据固定两个测点。单据要写明最没把握的湿度/开罐时长组合（`uncertainty_note`）和每个测点的选罐理由（`selection_note`），并在两种设计里二选一：

| design | 选点规则 | 能看出的差异 |
|---|---|---|
| `can_variance` | 同湿度、同开罐时长，两只**不同**的完好罐 | 罐间差异 |
| `decay` | 同湿度、**同一只罐**，两个不同开罐时长夹住目标时长 | 开罐衰减 |

约束与状态机（迁移 `040_lab_sampling.sql`，领域逻辑在 `domain/lab_sampling.py`）：

1. 抽样与领罐同时提交：`GET /ball-lots/{lot}/reservable-cans` 先核对候选罐，`POST /lab-sampling-requests` 一次预领两个测点。只挑封证完好、未领用、未转实验且当前未被预领的比赛罐；提交后同批仍须至少留一只这样的罐给赛场，否则整单回滚。已经领走的罐不会被拆。
2. 预领只在 `ball_cans.lab_reservation_id` 上挂账，罐仍是 `match_stock`、封证用途仍是 `match_issue`，因此还不能录读数。
3. `POST /lab-sampling-requests/{ref}/unseal` 确认拆封后，才把罐转成 `lab_sample`、写入 `lab_can_conversions` 并把封证用途改为 `lab_sampling`。同一张单重试是幂等的：衰减方案同罐两点只转换一次，重试不重复扣罐。
4. `POST /lab-sampling-requests/{ref}/readings` 只接受实测读数，落库走与实验录入相同的 `bounce_observations` 唯一写入路径；测点的开罐时长和湿度取自补测单规划，调用方无法篡改。**预计读数在实测前不会写入任何观测表，因此不会被算进资格。**
5. `POST /lab-sampling-requests/{ref}/cancel` 在拆封前取消并释放预领；已记录读数的单据不可取消。

补测读数会改变同批回弹证据，沿用既有规则：证据哈希变化后旧资格失效，需要重跑 `lot-qualifications`。

## 启动

```sh
cp .env.example .env
docker compose config --quiet
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
```

`docker compose port gateway 80` 查询网关地址。`GET /health` 检查服务，`GET /openapi.json` 查请求契约。 `POST /auth/login` 接收 `username`、`password` 并返回 Bearer Token。演示账号是 `admin`、`operator`、`viewer`，对应密码为 `admin-wangxu-demo`、`operator-wangxu-demo`、`viewer-wangxu-demo`。

值班人员从 `GET /ball-stock` 核对罐封，`POST /matches` 建场次，`POST /matches/{code}/lot-qualifications` 指定批号，轮询 `GET /jobs/{id}` 后由主管用 `POST /matches/{code}/sets/{set_number}/cans` 按盘发球。裁判填写领用记录的 `/opening` 和 `/incidents`。主管完成 `/replacement` 后，`GET /matches/{code}/consumption` 读该场消耗链。

| 部件 | 职责 |
|---|---|
| Python 3.12 / FastAPI | 库存、赛事与消耗签收 |
| scikit-learn | 高斯过程均值和不确定性 |
| PostgreSQL | 罐证、作业、盘位及换球 |
| Redis | worker 心跳 |
| Nginx | HTTP 网关 |
| Compose | 五服务生命管理 |

`.env.example` 提供三个宿主端口、凭据示例、JWT 密钥与种子开关。初次种子可覆盖 `DEMO_ADMIN_PASSWORD`、`DEMO_OPERATOR_PASSWORD`、`DEMO_VIEWER_PASSWORD`；用 `SEED_DEMO=false` 关闭自动演示。本地在 `backend/` 安装 `requirements.txt` 后，通过 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET`、`PROJECT_ID` 连接本地服务，运行 `uvicorn main:app` 和 `python -m core.queue_worker`。

## 模型

至少三只抽样罐和 12 条固定落高读数，为开罐累计分钟及相对湿度拟合标准化特征。固定 RBF 与白噪声核训练高斯过程，求该场次的回弹均值与标准差。均值的 ±1.96 个模型标准差完整落在内部区间才建议领用。缺失试验、变量不独立或超过观测范围时保留拒绝，清晰区分物理开封证和批次模型。新增弹跳证据会使旧资格失效，保留该作业历史。

`backend/domain/` 包含仓库、实验、赛事、补测抽样和现场消费，`backend/migrations/` 建领域记录（`040_lab_sampling.sql` 为每班两次落球的补测单、预领与拆封转换）。场地面、罐类别和换球原因在 `domain/contracts.py` 定义，对应迁移 010 和 030。本地离线测试用 `pip install -r backend/requirements-dev.txt` 后在 `backend/` 运行 `python -m pytest tests/`，覆盖补测单契约、GP 判定与抽样状态机，无需数据库。MIT License，见 [LICENSE](LICENSE)。
