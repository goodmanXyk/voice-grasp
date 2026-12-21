# TMS API 对接文档（设备端 / 订单系统）

> TMS 只负责一件事：**任务状态**。设备端通过心跳上报在线、轮询待领取任务、
> 领取/完成/失败子任务；TMS 据此推进状态，不关心设备内部如何执行。

- 服务地址：`http://<服务器IP>:8000`
- 所有时间均为**东八区本地时间**（Asia/Shanghai）
- 所有接口前缀：`/api/v1`
- 除登录、心跳外，均需请求头：`Authorization: Bearer <token>`

---

## 0. 概念模型（用一个类比理解）

| 概念 | 类比 | 说明 |
|---|---|---|
| 场地 Site | **公司** | 公司的总部/园区，可包含多个区域 |
| 任务模板 Template | **展厅 / 卫生间 / 大会议室** | 公司里的一个区域/工作场景，属于某个场地 |
| 站点 Station | **该区域内的导航点位** | 出餐口、工位/放置点、充电点等；绑定到模板 = 加入该区域点位集合 |
| 任务 Task | **一次服务流程** | 在某个区域（模板）下执行，下单时指定目标放置点 |
| 子任务 SubTask | **执行阶段** | 每个阶段由一台设备执行（咖啡机做咖啡 → Lumi 配送） |

要点：
- 模板只定义“这个区域有哪些点位能走”，**不定义顺序**；
- 执行顺序、空闲回充电点等由机器人程序自主决定，TMS 只管理任务状态；
- 换工作区域 = 换模板，点位集合随之改变。

## 1. 认证

### 1.1 登录获取 Token
```http
POST /api/v1/auth/login
Content-Type: application/json

{"username": "admin", "password": "由本地配置"}
```
响应：
```json
{
  "access_token": "eyJ...",
  "token_type": "bearer",
  "user": { "id": "...", "username": "admin", "role": "admin" }
}
```
之后所有请求带：`Authorization: Bearer eyJ...`

> 建议：为每台设备建一个用户（如 `coffee_robot` / `lumi`），设备程序用自己账号登录拿 Token。

---

## 2. 设备心跳（判断设备在线）

设备端程序**定时**（建议 10~30 秒一次）调用：

```http
POST /api/v1/devices/{device_id}/heartbeat
Authorization: Bearer <token>
```
- 成功 → 设备置为 `online`，记录 `last_seen_at`
- 超过 60 秒未心跳 → TMS 自动置为 `offline`
- 新增设备时，**状态只需要管“启用/禁用”**（`is_enabled`），在线与否完全由心跳决定

如何拿到 `device_id`：登录后调 `GET /api/v1/devices`（列表里每个设备的 `id`）。

---

## 3. 基础数据（场地/设备/站点）

| 用途 | 接口 | 说明 |
|---|---|---|
| 场地列表 | `GET /api/v1/sites` | 查 `id` |
| 设备列表 | `GET /api/v1/devices` | 查 `id`（`is_enabled` 开关） |
| 站点 | **不需要 API** | 站点由你们在网页后台/Navicat 里设置，模板步骤用 `station_code` 引用即可 |

---

## 4. 任务模板（先建模板，再建任务）

```http
POST /api/v1/templates
Authorization: Bearer <token>
Content-Type: application/json

{
  "site_id": "场地id",
  "name": "咖啡配送模板",
  "code": "TPL-COFFEE",
  "template_type": "配送",
  "is_enabled": true
}
```
- **模板 = 一个工作场景 + 点位集合**：只定义名称/编号/类型，不定义执行顺序
- 站点在网页后台「站点管理」新建/编辑时**绑定到模板**，即加入该模板的点位集合
- 点位集合 = 该场景下机器人可以导航的全部站点（含出餐口、各工位/放置点、充电点等；换场景就换模板、换点位）
- 机器人领取任务后，调用下面接口拉取点位集合，**按自身程序流程自主导航**（先取餐、再送达、空闲回充电点，均由机器人程序决定，TMS 不参与）

### 4.1 拉取模板点位集合（机器人导航用）
```http
GET /api/v1/templates/{template_id}/stations
Authorization: Bearer <token>
```
返回该模板下全部绑定站点（名称/编号/坐标/类型）。

---

## 5. 创建任务（母任务 = 多个子任务）

### 5.1 单设备任务（所有步骤由一台设备执行）
```http
POST /api/v1/tasks
Authorization: Bearer <token>
Content-Type: application/json

{
  "template_id": "模板id",
  "device_id": "设备id",
  "name": "巡逻任务-001"
}
```

### 5.2 多设备母任务（咖啡机器人 + Lumi 协同）⭐
```http
POST /api/v1/tasks
Authorization: Bearer <token>
Content-Type: application/json

{
  "template_id": "模板id",
  "subtask_device_ids": ["咖啡机器人设备id", "Lumi设备id"],
  "target_station_code": "DESK-3",
  "name": "咖啡订单-20260806-001"
}
```

> 模板与设备也支持直接用**短编号（code）**，无需 UUID（推荐设备端/脚本使用）：
> ```json
> {
>   "template_code": "CF-001",
>   "device_codes": ["Coffee-01", "Lumi-01"],
>   "name": "咖啡订单-001",
>   "status": "pending"
> }
> ```
> 编号可通过 `GET /api/v1/templates` / `GET /api/v1/devices` 查询获取。
- `subtask_device_ids`：按执行阶段为每个子任务指定设备（有几个设备就几个子任务，顺序即执行顺序）；也可用 `device_codes` 传设备编号列表
- `template_code`：模板编号（与 `template_id` 二选一）
- `target_station_code`：**目标放置点**（下单时确定的工位/放置点编号，必须属于该模板的点位集合；不传表示无固定目标，如巡检）
- `status`：初始状态（可选，默认 `created`；传 `queued` 则直接进入待领取，设备立即可领取）
- 子任务 = 执行阶段（咖啡机做完 → Lumi 配送），**不包含站点步骤**；具体导航顺序由机器人程序决定
- 返回 `201`，响应体含 `id`、`task_no`、`target_station_*`、`subtasks[]`（每个子任务带 `seq`、`status`、`device_id`）

---

## 6. 设备端核心流程（轮询 → 领取 → 完成/失败）

### 6.1 轮询“我待领取的任务”
设备定时（建议 2~5 秒）轮询：
```http
GET /api/v1/tasks/pending?device_id={我的设备id}
Authorization: Bearer <token>
```
返回按创建时间升序的任务数组（每个任务含 `subtasks`，其中 `status=pending` 的即该设备要执行的下一步）：
```json
{
  "items": [{
    "id": "任务id",
    "task_no": "T2026...",
    "name": "咖啡订单-001",
    "status": "queued",
    "subtasks": [
      { "seq": 0, "station_code": "OUT-1", "device_id": "咖啡机器人id", "status": "pending" },
      { "seq": 1, "station_code": "DESK-1", "device_id": "Lumi设备id", "status": "pending" }
    ]
  }]
}
```
> 判断逻辑：母任务状态为 `created / queued / running`，且**按顺序第一个未完成**的子任务属于该设备。
> 领取后：调用 `GET /api/v1/templates/{template_id}/stations` 拉取点位集合，按自身流程导航；任务详情里的 `target_station_code` 即本次的送达目标。

### 6.2 领取子任务（接受任务）
```http
POST /api/v1/tasks/{task_id}/subtasks/{seq}/claim
Authorization: Bearer <token>
```
- 子任务 `pending → claimed`，母任务进入 `claimed`（已领取）
- 若设备已被其他任务占用 → `409`

### 6.3 开始执行（设备开始工作）
```http
POST /api/v1/tasks/{task_id}/subtasks/{seq}/start
Authorization: Bearer <token>
```
- 子任务 `claimed → running`，母任务进入 `running`（正在执行）

### 6.4 完成子任务
```http
POST /api/v1/tasks/{task_id}/subtasks/{seq}/complete
Authorization: Bearer <token>
```
- 该子任务 `running → completed`
- 若非最后一个 → 下一个子任务进入“待领取”，轮到下一台设备轮询领取
- **若是最后一个 → 母任务自动 `completed`**

### 6.5 上报失败
```http
POST /api/v1/tasks/{task_id}/subtasks/{seq}/fail?message=咖啡机制作失败
Authorization: Bearer <token>
```
- 该子任务 `failed`，母任务 `failed`，其余未执行子任务 `skipped`

---

## 7. 查询任务

### 7.1 当前任务列表（按条件过滤）
```http
GET /api/v1/tasks?status=running&device_id={设备id}&page=1&page_size=20
Authorization: Bearer <token>
```
支持过滤：`keyword`（名称/编号）、`site_id`、`device_id`、`status`、`caller`、`date_from`、`date_to`

### 7.2 任务详情（含所有子任务状态）
```http
GET /api/v1/tasks/{task_id}
Authorization: Bearer <token>
```

### 7.3 其它操作
| 操作 | 接口 | 说明 |
|---|---|---|
| 启动（入队） | `POST /api/v1/tasks/{id}/start` | `created → queued` |
| 取消 | `POST /api/v1/tasks/{id}/cancel` | 可取消 created/queued/running |
| 重试 | `POST /api/v1/tasks/{id}/retry` | 仅 failed |
| 删除 | `DELETE /api/v1/tasks/{id}` | 仅非排队/运行中 |

---

## 8. 状态枚举

母任务 `status`：
| 值 | 含义 |
|---|---|
| `pending` | **待领取**：设备可轮询领取 |
| `claimed` | **已领取**：设备已接受任务 |
| `running` | **正在执行**：设备开始工作 |
| `completed` | **完成**：全部阶段完成 |
| `failed` | **失败**：某阶段失败 |
| `cancelled` | **取消** |

子任务 `status`（每个子任务 = 一台设备的一个执行阶段，**不包含导航步骤**）：
| 值 | 含义 |
|---|---|
| `pending` | **待领取** |
| `claimed` | **已领取**（设备已接受） |
| `running` | **正在执行**（设备开始工作） |
| `completed` | 完成 |
| `failed` | 失败 |
| `skipped` | 跳过（母任务失败/取消时） |

---

## 9. 完整案例：扫码下单 → 咖啡机器人制作 → Lumi 配送

**前提**：已建好模板（2 步：OUT-1 出餐口、DESK-1 工位），两台设备已在 TMS 注册并各自登录拿 Token。

### 步骤 1：用户扫码下单，订单系统创建母任务
```http
POST /api/v1/tasks
{
  "template_id": "模板id",
  "subtask_device_ids": ["咖啡机器人id", "Lumi设备id"],
  "name": "咖啡订单-20260806-001"
}
```
→ 返回 `task_id`，母任务 `created`，两个子任务 `pending`。

### 步骤 2：咖啡机器人轮询到“待领取”并领取
```http
GET  /api/v1/tasks/pending?device_id=咖啡机器人id        # 看到该订单，seq=0
POST /api/v1/tasks/{task_id}/subtasks/0/claim           # 领取，子任务 running，母任务 running
```
→ 执行机械臂程序，制作完成后把咖啡放到出餐口。

### 步骤 3：咖啡机器人上报完成
```http
POST /api/v1/tasks/{task_id}/subtasks/0/complete
```
→ 子任务 0 `completed`，子任务 1（Lumi 负责）变为“待领取”。

### 步骤 4：Lumi 轮询到并执行配送
```http
GET  /api/v1/tasks/pending?device_id=Lumi设备id          # 看到该订单，seq=1
POST /api/v1/tasks/{task_id}/subtasks/1/claim
POST /api/v1/tasks/{task_id}/subtasks/1/complete         # 送达工位后上报完成
```
→ **母任务自动 `completed`**，整个订单闭环结束。

### 状态流转总览
```
母任务:  created → (claim) running → (最后一步 complete) completed
子任务0: pending →(咖啡机 claim) running →(complete) completed
子任务1: pending →(Lumi claim) running →(complete) completed
```
任一步骤 `fail` → 母任务 `failed`，其余子任务 `skipped`，可人工在后台重试。