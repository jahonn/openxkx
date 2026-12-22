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
│   └── supervise_train.sh      # 练功脚本异常退出时自动重启
├── menpai/                     # 门派 bot
│   ├── __init__.py
│   └── wudang/                 # 武当
│       ├── __init__.py
│       ├── wdq.py              # 冲虚道长新手任务循环
│       ├── wudang_quests.py    # 五行阵走位、龟泉取水等
│       └── train_wudang.py     # 紫霄殿练功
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

## 特性

- **后台守护进程 + Unix socket 控制**：连接常驻后台，多个脚本可以通过 `ctl.sock` 发送指令、查询连接状态；支持 TCP keepalive，便于及时发现半开连接。
- **炼丹炉火颜色识别**：炼丹任务中读取原始输出里的 ANSI 颜色代码，判断炉火核心颜色并自动 `change H` / `change M` / `change L` 调火。
- **五行阵演练**：识别教习宣布的正五行 / 反五行规则和自己的初始站位，按相生 / 相克顺序自动 `zouwei`。
- **发言指令拦截**：默认拦截 `chat`、`say`、`tell`、`shout` 等公共/私聊发言指令，避免脚本误发言（确有需要时可用 `--allow-speech` 放开）。
- **指令限速**：指令之间保持最小间隔，遇到“你说话太快”等提示时退避。
- **自动重连登录**：检测守护进程层面的断线标记并重新连接、登录；密码以 secret 方式发送，日志中以 `********` 记录。
- **状态解析**：解析 `hpbrief`、`skills` 等输出，按精、气、饥渴状态安排睡觉、进食、喝水。

## 说明

- 本项目与《北大侠客行》官方无关，仅供学习交流。使用自动化脚本前请阅读并遵守游戏的规则与管理规定，自行承担使用风险。
- 游戏中的验证环节（如 fullme）请按游戏规则由玩家本人完成。
- 请勿把 `account.json` 或包含密码的日志提交到公开仓库。

## License

[MIT](LICENSE)
