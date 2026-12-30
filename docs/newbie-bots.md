# 新号可复用 bot 模块

数据目录默认是仓库根目录。多号同时使用时，给每个号设置不同的 `OPENXKX_DIR`，日志和状态文件会写到各自目录。

这两个脚本会通过已有的 `base.bot.Bot` 向当前数据目录里的游戏会话发指令。不要在别的流程正在占用同一会话时启动它们。

## 长安男爵免战破案 `quests/changan_baron.py`

京兆府侧厅 `ask shaoyin about 任务信息` 查看任务，`record <任务标识>` 接单。任务地点在列表里固定显示「某地」，脚本从当前位置向外寻找外观为「行人」的路人，再在案发点周边 2～3 格回溯遍历，`look` 路人并 `ask <路人> about 消息`。

排除规则：

- 无辜路人要么不说，要么说真话。
- 盗贼要么不说，要么说假话。
- 某人说出特征 X 时，除他以外不符合 X 的人都排除；若他自己符合 X，则他也无辜。

只有候选唯一、已询问人数达到证据下限（默认 5）、并且已经问过所有已发现路人时，才 `testify <id>`。脚本禁止 `ask <id> about 盗贼` 以及 kill/fight/hit。指认成功后沿来路回到侧厅 `ask shaoyin about 领赏`，累计贡献写入 `baron_state.json`。

衣服和鞋子的深浅来自 ANSI 前景色，普通 `session.log` 已经去掉颜色。在线 look 会尝试从同目录 `session.raw.log` 还原颜色；颜色未知时该特征不参与排除。

```bash
python3 quests/changan_baron.py list
python3 quests/changan_baron.py solve --dry-run
python3 quests/changan_baron.py run --rounds 1 --priority 挑战,普通,简单
python3 -m quests.changan_baron run --rounds 1 --wait-minutes 12 --priority 挑战,普通,简单,困难
python3 quests/changan_baron.py offline session.log --ansi session.raw.log
```

`solve` 假定人已经在案发点附近。`run` 假定从京兆府侧厅出发，结束后回到侧厅。

## 零潜能基础练功 `common/free_train.py`

- `climb`：扬州中央广场大榕树 `climb tree`，免费练基本轻功，默认到 50。不在树旁时停止。
- `read`：`sleep` 后循环 `du shu for N`，免费读《说文解字》练读书写字，默认到 101。出现「过于疲倦」会自动睡觉。

食物或饮水偏低时自动吃喝，并在允许时调用 `common.fullme.solve_fullme`。`--max-minutes` 到时退出；SIGINT/SIGTERM 或数据目录中的 `free_train.stop` 也会退出。循环在前台运行，不留后台进程。日志为 `free_train.log`。

```bash
python3 common/free_train.py --mode climb --target 50 --max-minutes 60
python3 common/free_train.py --mode read --target 101 --read-count 8 --max-minutes 60
```

## 测试

仓库测试用 unittest 运行：

```bash
python3 -m unittest discover -s tests
```
