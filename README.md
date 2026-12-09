# 邻膳 · 社区配餐替代菜召回

在过敏原、供货和运输限制下，把长者餐配送餐位替换为可包装代餐。

永台配送厨房为周边社区提供长者餐。营养师和社区班组维护送餐线路以及饮食约束，仓配接收带签章的替代预留。

配餐班先按菜系、标签、厨师准入表和库存成熟窗口合并候选。需要核对明确过敏申报、停售、口感协议、运输温控和实际份数。每次预留绑定餐位、批次和配方版本。停售会立刻使未打包的凭证失效。

## 快速启动

```sh
python3 -m app seed
python3 -m app demo
python3 -m unittest -q
docker compose up -d --build --wait
```

HTTP 网关默认监听本机 `19722` 端口，`GET /health` 可检查就绪。开发演示账号分别为 viewer、operator、admin，口令为对应角色加 `-demo`。正式启动前设置 `SERVICE_SECRET` 及三个角色的独立密码。

`POST /session` 提交角色和口令，返回短期签名令牌。调用 `POST /commands/<name>` 时发送 JSON 请求和 Bearer 令牌。CLI 使用 `python3 -m app call <name> --body '{}' --role <role>` 调同一业务指令。随时可用 `python3 -m app commands --role operator` 查看操作列表。

## 业务指令

| 指令 | 最低角色 |
| --- | --- |
| `register-route` | admin |
| `register-meal-slot` | operator |
| `revise-cutoff` | operator |
| `route-slots` | viewer |
| `register-dish` | operator |
| `receive-portion-batch` | operator |
| `record-waste` | operator |
| `dish-inventory` | viewer |
| `batch-waste` | operator |
| `approve-declaration` | admin |
| `revise-diet` | admin |
| `stop-sales` | admin |
| `declaration-status` | operator |
| `meal-allergens` | operator |
| `approve-substitute` | operator |
| `remove-substitute` | operator |
| `recall-substitutions` | viewer |
| `approved-substitutes` | viewer |
| `reserve-substitution` | operator |
| `release-substitution` | operator |
| `pack-substitution` | operator |
| `verify-substitution` | operator |
| `exchange-substitution` | operator |
| `exchange-options` | operator |
| `open-receipts` | operator |

具体字段以及故障恢复参见 [业务操作](docs/meal-fallback.md)。

## 目录结构

```text
app.py               HTTP 服务和命令行入口
domain/              业务模型、规则和版本状态
  schema.sql         初始业务表
  migrations/       按顺序安装的业务数据约束
  routes.py  配送餐位与班次
  recipes.py  菜品凭证和出餐批
  guards.py  过敏和禁售清单
  fusion.py  多路代餐召回
  packing.py  代餐预留及确认
  commands.py       HTTP 与 CLI 指令映射及角色
  seed.py           样例播种和终端业务演示
runtime/            标准库 HTTP、鉴权、SQLite 连接和后台服务
fixtures/           演示场景的业务输入
tests/              独立 SQLite 测试和领域断言
docs/               业务操作、角色、恢复、持久化和接口说明
Dockerfile          Python 3.11.2 镜像
docker-compose.yml  网关、API、后台任务、快照与审计
data/               本地运行时生成的 SQLite WAL 数据
```

## 运行条件

Python 3.11.2 标准库，SQLite WAL，Docker。运行命令前无需安装依赖。容器通过命名卷共同使用 SQLite 数据库，快照任务生成单独的可恢复副本。

项目采用 MIT 许可证。
