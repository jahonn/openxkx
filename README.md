# openxkx

openxkx 是一个用 Python 写的轻量级 MUD 客户端，附带一套**武当派**自动化脚本，用于文字网游《北大侠客行》（PKUXKX）。

它由一个常驻后台的 telnet 守护进程和若干上层脚本组成：守护进程保持与服务器的连接并把输出写入日志，上层脚本通过本地 Unix socket 发送指令、跟踪日志、按规则自动执行练功和门派新手任务。

## 目录结构

代码按四类组织：**主客户端**、**基础 bot**、**通用 bot**、**门派 bot**。

```
openxkx/
├── client/                     # 主客户端
│   ├── __init__.py
│   └── mud.py                  # telnet 客户端与后台守护进程
├── base/                       # 基础 bot
│   ├── __init__.py
│   ├── bot.py                  # 自动化基础层
│   └── triggers.py             # 正则触发器引擎
├── common/                     # 通用 bot（跨门派 / 通用）
│   ├── __init__.py
│   ├── supervise_train.sh      # 练功脚本异常退出时自动重启
│   ├── gps.py                  # 通用 GPS 导航：地图、定位、最短路、自动行走
│   └── maps/
│       └── wudang.json         # 武当山房间图（来自实际游戏记录）
├── menpai/                     # 门派 bot
│   ├── __init__.py
│   └── wudang/                 # 武当
│       ├── __init__.py
│       ├── wdq.py              # 冲虚道长新手任务循环
│       ├── wudang_quests.py    # 五行阵走位、龟泉取水等
│       └── train_wudang.py     # 紫霄殿练功
├── tests/
│   └── test_gps.py             # GPS 模块单元测试
├── account.example.json        # 账号配置示例
├── README.md
└── LICENSE
```

| 分类 | 文件 | 作用 |
| --- | --- | --- |
| 主客户端 | `client/mud.py` | telnet 客户端与后台守护进程：telnet 协商、ANSI 清理、会话日志、Unix socket 控制接口 |
| 基础 bot | `base/bot.py` | 自动化基础层：跟踪 `session.log`、指令限速、发言指令拦截、断线检测与自动重连登录、技能/状态解析 |
| 基础 bot | `base/triggers.py` | 正则触发器引擎（冷却、分组、优先级） |
| 通用 bot | `common/supervise_train.sh` | 练功脚本异常退出时自动重启 |
| 通用 bot | `common/gps.py` | 通用 GPS 导航：加载 `common/maps/` 地图，按房间名+出口+描述定位，Dijkstra 最短路，驱动 bot 逐步行走并校验、重定位 |
| 通用 bot | `common/maps/wudang.json` | 武当山房间图：69 个房间、129 条有向边，全部来自实际游戏记录中观察到的房间与成功移动 |
| 门派 bot | `menpai/wudang/wdq.py` | 冲虚道长新手任务循环：阵法、采气、炼丹（按炉火颜色调火）、诵经等，含武当山内导航 |
| 门派 bot | `menpai/wudang/wudang_quests.py` | 武当新手任务：五行阵走位、龟泉取水等 |
| 门派 bot | `menpai/wudang/train_wudang.py` | 紫霄殿练功：打坐提升内力、向谷虚道长学习基本功与武当武功（单实例文件锁） |

## 快速开始

环境要求：Python 3.8+（仅使用标准库），Linux / macOS。请在仓库根目录下运行以下命令。

```bash
git clone https://github.com/jahonn/openxkx.git
cd openxkx

# 1. 配置账号（account.json 已被 .gitignore 忽略，不会被提交）
cp account.example.json account.json
chmod 600 account.json
# 编辑 account.json，填入你的英文 ID、角色中文名和密码

# 2. 启动后台守护进程并登录（主客户端）
python3 client/mud.py start mud.pkuxkx.net 8081
python3 client/mud.py login

# 3. 查看输出 / 发送指令（主客户端 / 基础 bot）
python3 client/mud.py read
python3 base/bot.py do "look" "hp"

# 4. 自动化（门派 bot / 通用 bot，按需）
python3 menpai/wudang/train_wudang.py martial 20     # 学习武功到 20 级
python3 menpai/wudang/train_wudang.py learn 60 80    # 学习道学 / 读书写字
python3 menpai/wudang/wdq.py loop 35                 # 刷冲虚道长新手任务 35 分钟
bash common/supervise_train.sh                       # 守护练功脚本

# 5. 结束
python3 client/mud.py stop
```

各 Python 脚本也可以用模块方式运行，效果相同，例如：

```bash
python3 -m client.mud status
python3 -m base.bot status
python3 -m menpai.wudang.train_wudang martial 20
python3 -m menpai.wudang.wdq loop 35
```

`account.json`、运行时生成的日志（`session.log`、`bot.log`、`quest.log`、`train.out` 等）、`ctl.sock`、`daemon.pid`、`train.lock` 都放在**仓库根目录**；也可以用环境变量 `OPENXKX_DIR` 指定其它数据目录。

`account.json` 中使用到的字段：`id`（英文 ID）、`password`（密码）、`name`（角色中文名，用于识别五行阵中点到自己的走位提示）、`host`、`port`。

## 通用 GPS 导航（`common/gps.py`）

`common/gps.py` 提供跨门派可用的导航能力，只依赖 Python 标准库：

- `Room` / `Edge`：房间（`id`、`name`、`area`、`exits`、`desc_keywords`、`aliases`）和有向边（`to`、`cmd`、`cost`、`special`、`note`）。
- `WorldMap`：从 `common/maps/*.json` 加载一个或多个地图。
  - `locate(room_name, exits=None, area=None, prev_room_id=None, desc=None, last_cmd=None)`：按房间名、`look` 显示的出口、描述关键词和上一个已知房间定位，返回候选房间 id（最可能的在前）。用于区分同名房间，例如多个「石阶」「上十八盘」「山路」「小校场」，以及两间「客房」。
  - `find_path(start_id, goal, avoid_special=False)`：Dijkstra 最短路，返回 `[(cmd, expected_room_id, expected_room_name), ...]`；`goal` 可以是房间 id，也可以是唯一的房间名或别名（同名时取最近的一个）。已在目标返回 `[]`，不可达返回 `None`。
  - `resolve`、`check`、`save_json`、`load_json`、`merge`：名称解析、完整性检查、保存，以及合并外部房间图（支持以 id 为键的 rooms 字典和单独的 `edges` 列表，可用 `id_prefix` 避免 id 冲突），便于以后导入更大的 PKUXKX 地图数据。
- `Navigator(bot, world)`：配合 `base.bot.Bot` 使用（只需要 `send(cmd, wait=...)`）。
  - `where()`：`look` 后解析房间名、出口和描述，返回定位到的候选房间 id。
  - `go_to(goal, max_retries=3)`：定位当前位置、计算最短路、逐步行走并核对到达房间；遇到“你现在正忙着呢”“动作还没有完成”等忙状态会重试，遇到“这个方向没有出路”或偏离路线时重新定位并重新规划。

### 地图格式（`common/maps/`）

```json
{
  "format": "openxkx-map", "version": 1, "area": "武当",
  "rooms": [
    {"id": "wd.shifangtang", "name": "十方堂", "area": "武当",
     "exits": ["e", "n", "ne", "nw", "sd", "se", "sw", "w"],
     "desc_keywords": ["紫霄宫的朝拜殿"],
     "links": [{"to": "wd.zixiaodian", "cmd": "n", "cost": 1}]}
  ]
}
```

方向统一使用缩写（`n`、`sd`、`nwu`、`up`、`enter`、`out` 等），加载时会把 `north`、`southdown` 这类全称自动转换为缩写。`exits` 是 `look` 中列出的出口；`links` 只收录实际走过的移动，所以某些反向边可能暂时缺失。`enter` / `out` 这类特殊出口标记为 `special`，可用 `avoid_special=True` 避开。

`wudang.json` 目前包含 69 个房间、129 条边。由于只收录实际走过的边，武当山门一侧（遇真宫 → 进山门 → 元和观 → … → 磨针井 → 太子坡）目前只能单向走向上山方向，从十方堂无法规划到这些房间。

### 离线命令行

```bash
python3 -m common.gps path wd.kefang_sleep 十方堂     # 最短路（起点同名时请用房间 id）
python3 -m common.gps path wd.danfang 复真观二层
python3 -m common.gps locate 石阶 --exits "northeast southup" --prev wd.yuanheguan
python3 -m common.gps rooms --area 武当
python3 -m common.gps info wd.danfang
python3 -m common.gps check                           # 检查是否有指向不存在房间的边
```

### Python 用法

```python
from common.gps import WorldMap, Navigator
from base.bot import Bot

world = WorldMap.load()                     # 读取 common/maps/*.json
print(world.find_path("wd.shifangtang", "丹房"))

nav = Navigator(Bot(), world)               # 需要已启动的 mud.py 守护进程
print(nav.where())
nav.go_to("复真观二层")
```

### fullme 自动验证（`common/fullme.py`）

`common/fullme.py` 用 Google AI Studio 的 Gemini 视觉模型识别 fullme 验证码，只用 Python 标准库：

- 从 `fullme` 命令输出中取出 `robot.php` 链接，重复加载页面取得多帧图片（每帧干扰不同、汉字相同），同时提取网页上的可见文字。
- 把多帧图片、`fullme` 命令的游戏输出文字和网页文字一起交给 Gemini；提示词要求先阅读游戏输出、网页或图片里的规则/提示（要选哪些字、按什么顺序），没有特殊提示时识别各帧中相同的主要汉字，只输出最终要提交的汉字。
- 提交 `fullme <答案>`，看到「你突然感到精神一振」即成功；答错会重新取图再试一次。遇到冷却、上一次未完成的 fullme（用 `fullme 1` 放弃后重开）、缺少 API key 或接口报错时，只记录到 `bot.log` 并返回失败，不会让调用方崩溃。
- `menpai/wudang/wdq.py` 在冲虚道长提示需要 fullme 时自动调用它，成功后继续做任务；失败后至少等 5 分钟（冷却时 15 分钟）再试。

配置：`GEMINI_API_KEY`（必需）和可选的 `OPENXKX_GEMINI_MODEL`（默认 `gemini-3-flash-preview`，输出上限 4096；模型报错、超时或返回空时依次改用 `gemini-3.1-flash-lite`、`gemini-3.5-flash-lite`）。答错后的重试会换模型交叉核对：可选的 `GEMINI_RETRY_MODEL`（若设置）→ `gemini-3.1-flash-lite` 高强度思考 → `gemini-3.5-flash-lite` → `gemini-3-flash-preview`，并跳过已被拒绝的答案。优先读环境变量，其次读数据目录下的 `.env`（已被 `.gitignore` 忽略，建议 `chmod 600`）。

```bash
python3 common/fullme.py --test-images a.jpg b.jpg c.jpg   # 只识别本地图片，不进游戏
python3 common/fullme.py --solve                          # 在已登录的守护进程上做一次 fullme
```

### 测试

```bash
python3 -m unittest discover -s tests -v
```

## 特性

- **后台守护进程 + Unix socket 控制**：连接常驻后台，多个脚本可以通过 `ctl.sock` 发送指令、查询连接状态；支持 TCP keepalive，便于及时发现半开连接。
- **炼丹炉火颜色识别**：炼丹任务中读取原始输出里的 ANSI 颜色代码，判断炉火核心颜色并自动 `change H` / `change M` / `change L` 调火。
- **五行阵演练**：识别教习宣布的正五行 / 反五行规则和自己的初始站位，按相生 / 相克顺序自动 `zouwei`。
- **发言指令拦截**：默认拦截 `chat`、`say`、`tell`、`shout` 等公共/私聊发言指令，避免脚本误发言（确有需要时可用 `--allow-speech` 放开）。
- **指令限速**：指令之间保持最小间隔，遇到“你说话太快”等提示时退避。
- **自动重连登录**：检测守护进程层面的断线标记并重新连接、登录；密码以 secret 方式发送，日志中以 `********` 记录。
- **状态解析**：解析 `hpbrief`、`skills` 等输出，按精、气、饥渴状态安排睡觉、进食、喝水。

- 新号可复用模块：长安男爵免战破案与零潜能练功，见 [docs/newbie-bots.md](docs/newbie-bots.md)。

## 说明

- 本项目与《北大侠客行》官方无关，仅供学习交流。使用自动化脚本前请阅读并遵守游戏的规则与管理规定，自行承担使用风险。
- 游戏中的验证环节（如 fullme）请按游戏规则由玩家本人完成。
- 请勿把 `account.json` 或包含密码的日志提交到公开仓库。

## License

[MIT](LICENSE)
