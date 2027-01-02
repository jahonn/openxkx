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

## 扬州持续免费练功 `common/continuous_train.py`

从扬州中央广场开始，先爬大榕树练基本轻功到 50，达到目标或游戏提示免费上限后，转入扬州客店里间读《说文解字》，默认到 101。复用 `common/free_train.py` 的解析函数。食物或饮水低于 55% 时连续补给到 90%；食物耗尽去醉仙楼买烤鸡腿，清水耗尽去春来茶馆 `fillall`。补给失败、位置不明、连接多次失败、连续无进展或游戏要求验证时安全停止。每 3 分钟检查年龄，默认满 16 岁停止，交给药浴任务。

每次练功前用 `hpbrief` 检查气血和精神；任一项降至 65% 及以下，或出现「你身子发虚」时，原地休息到 90% 再继续。恢复过慢时，只在确认位于已知安全房间后去客店睡觉。昏倒后等待清醒；位置暂时无法识别时最多读取 7 次，确认处于已知扬州房间（或保留的长安三秦客栈返程路线）后才返回。始终无法识别则安全停止。

游戏因长时间未 fullme 而省略小地图时，按各房间的长描述区分扬州北大街、南大街和客店，避免停止练功。

遇到游戏图片验证时，脚本以 `verification_required` 停止并释放角色锁，不会自行重启。状态文件记录停止原因，后续巡检可据此确认角色已停止；处理验证后仍需重新启动练功。

必须通过 `OPENXKX_DIR` 指定独立角色目录。使用文件锁避免同一目录运行多个进程。

```bash
export OPENXKX_DIR=/path/to/account
python3 -m common.continuous_train run --max-minutes 2 --character yourid
python3 -m common.continuous_train start --max-minutes 720 --stop-age 16 --character yourid
python3 -m common.continuous_train status
python3 -m common.continuous_train stop
```

日志为数据目录中的 `continuous_train.log`，状态为 `continuous_train.state`。`stop` 会等待进程退出，确认退出后再由其他任务操作该角色。前台 `run` 启动前若存在停止文件，需要先确认没有进程运行并删除停止文件；后台 `start` 在确认没有进程后会清除旧停止文件。

## 测试

仓库测试用 unittest 运行：

```bash
python3 -m unittest discover -s tests
```

## 曲阜石门寺抄经 `quests/qufu_chaojing.py`

新手挣钱任务，每轮完成后钱庄直接入账 100 两白银（1 两黄金）。实测流程（顾清和 2026-12-29 23:03、2026-12-30 10:23）：

1. 在石门寺 `ask sengren about job`。云游僧人给出「工号」，客户端不支持 MXP 时显示为 `robot.php` 图片链接。这张图是交任务用的口令，不是 fullme 验证；脚本下载图片并用 Gemini 识别。口令要在出发前识别好，因为僧人要求最好三分钟内回来交差。
2. `node walk sms_sjy` 到泰山经石峪，`write jing` 开始抄经。抄写期间再输 `write jing` 会提示「你不正忙着呢么？」，完成后提示「终于抄完了」或「已经抄了一本」。
3. `node walk sjy_sms` 回石门寺，`ask sengren about done`，再 `report <口令>`。成功时提示「我已经吩咐人存了100两银子到您的帐号」。口令错误会提示「口令不对，本次工作不能领取工钱」，本次作废，需要重新领任务；脚本会把错误答案告诉识别器后重试，最多 3 次。

路线：长安京兆府侧厅 →（e;n;w;w;n）关中马车行 → 乘马车 `gu yangzhou` / `qu yangzhou` → 扬州中原马车行 →（e;e;n…）中央广场 → `node walk yz_cj` 到石门寺。回程 `node walk cj_yz` 回扬州中央广场，（中央广场向南两步到春来茶馆对面的南大街，再 w;w 到马车行；只向南一步时西边是赌场），再乘马车回长安并走回侧厅。马车费从行旅通余额扣除。

食物或饮水低于 120 时自动吃烤鸡腿、喝水袋。日志写入数据目录下的 `qufu_chaojing.log`，口令图片存到 `captcha_debug/`。全程前台运行，不留后台进程。

```bash
OPENXKX_DIR=/path/to/account python3 -m quests.qufu_chaojing run --rounds 1
OPENXKX_DIR=/path/to/account python3 -m quests.qufu_chaojing run --rounds 1 --no-travel --no-return
OPENXKX_DIR=/path/to/account python3 -m quests.qufu_chaojing deposit
```

## 持续练功的自动资金补给 common/funding.py

持续练功现金不足时，通过 score 存款 和背包核对实际余额。钱庄存款不足默认取款额（10 两白银）时，取出剩余白银；必要时取剩余铜板。取款结果不明会停止，避免重复取款。

总资金确实不足时，命令行启动的持续练功默认在同一进程调用 quests/qufu_chaojing.py，完成 3 轮后返回扬州中央广场，再取款继续练功。每次轮数可用 --earn-rounds 调整，--no-auto-earn 可关闭自动赚钱。抄经失败最多尝试 2 轮，具体原因写入 continuous_train.log 和 qufu_chaojing.log。遇到真正的验证码、死亡或战斗会立即停止。

```bash
OPENXKX_DIR=/path/to/account python3 -m common.continuous_train fund --earn-rounds 3 --stop-age 18 --character <id>
```

continuous_train 与独立运行的 quests.qufu_chaojing 使用同一角色目录下的 continuous_train.lock，不会同时控制同一角色。

持续练功默认启用长格式 hpbrief 读取食物和饮水，每 15 分钟读取一次完整 hp 更新上限；可用 --no-compact-hp 关闭。简略移动信息无法直接识别时，会用 look 确认，确认到达后记录为成功。

## 药浴 `quests/yaoyu.py`

14 岁起每岁可在扬州贵妃浴场药浴一次，连续四年后有机会增加先天根骨。流程依据 Wiki「解密：晋阳药铺」和顾清和 14 岁、15 岁实测（2026-12-30 10:31–11:26）：

1. `note` 看是否已有「<年龄>岁时经历药浴」（笔记只保留最近一次），已泡过则 `run` 直接跳过。
2. `i` 检查生甘草、地骨皮、蛇床子。缺的去扬州当铺（中央广场 `s;e`）`list <药材>`，按 `im_N` 编号 `buy im_N`。地骨皮缺货时买枸杞后 `xiao gouqi`，生甘草缺货时买甘草后 `bo gancao`。身上已有枸杞、甘草而缺对应药材时，脚本先加工现有材料。2027-01-01 十六岁实测中扬州当铺和扬州药铺都没有蛇床子；此时脚本会过长江到临安府祚德庙购买（5 两白银），再原路渡江回扬州中央广场。去程：中央广场 `s;s;s;s;su;se;su;e` 到扬子津，`ask wenren about 过江`、`enter` 到京口渡，再经镇江、苏州、嘉兴到临安大理寺，`n;w` 到祚德庙。某些组合长路径 `node walk zjdk_hz` 会提示「你因为种种原因停了下来」，因此脚本逐段移动并使用内建 `walk suzhou`、`walk linan` 等路径。返程用内建 `walk jiaxing`、`walk zhenjiang`、`walk yangzhou` 到京口渡，`ask liang about 过江` 回扬子津。都买不到时脚本会停下并提示。船到岸后有时需要再次向船老大询问过江。
3. 去晋阳药铺找郝巴 `ask hao about 木桶`。路线不依赖路引：长安关中马车行 `gu qufu` 到曲阜，`e;e;n;n;nw;nw;nw` 到黄河南岸渡口，`ask zha hong about 过河` 后 `enter` 上船；北岸 `w;ne;nw;n;e` 到大河车马行 `gu jinyang`，晋阳 `sw;w;s` 到药铺。郝巴若说「你不是刚从我这拿过木桶？」，脚本 `save` + `quit` 重登（落在长安三秦客栈），再走一遍。
4. 回程：药铺 `n;e;ne` 到马车行 `gu beijing`，北京 `gu hebei` 到大河车马行，`w;s;se;sw;e` 到黄河北岸渡口，`ask jian qihua about 过河` 后 `enter`，南岸 `node walk qufudk_yz` 回扬州中央广场。
5. 灌温泉水（水壶已有温泉水时保留，直接去浴场）：扬州马车行 `gu xinyang`，信阳 `s;e;e;e;e;e;w;se;sd` 到汤泉池 `fill pot`（水壶里原有的水酒会被倒掉），原路返回。 返程：`nu;nw;w;w;w;w;n`（2027-01-01 实测只向西四步；五步会走到西门以北的城墙脚下）。
6. 贵妃浴场（中央广场 `s;s;w;w;e;e;s;w;w`）`give zhaodai 30 silver`，`enter`，男 `e` / 女 `w` 进浴室，`drop mu tong`，`look mu tong` 读编号。随身白银不足 30 两时停止。
7. **倒水前逐个 `drop jiudai` 放下所有牛皮酒袋**。15 岁实测时酒袋会抢 `pour tong`，把米酒倒进木桶；`drop 5 jiudai` 一次丢多个没有生效，所以逐个丢。然后 `add zi to N`、`add pi to N`、`add sheng gancao to N`，`pour tong` 至少 3 次且回复为温泉水，`look mu tong` 看到「一滩温泉水」后 `xizao N`。
8. 泡完 `out`，`wear all`，捡回酒袋，用 `note` 和 `score -xiantian` 核对。

移动与恢复：游戏提示「虽然不快，但离目标越来越近了」时，脚本重复同一方向，最多重试 5 次；江南路线任一步失败即停止。重登若回到扬州客店或客店里间，脚本会走回扬州中央广场；退出游戏的指令只发送一次。买完药材后若随身白银不足 30 两，脚本会到扬州钱庄只取出差额。角色死亡时停止；`run --stop-on-verification` 遇到人工验证时停止。

日志写入数据目录下的 `yaoyu.log`。全程前台运行。

```bash
OPENXKX_DIR=/path/to/account python3 -m quests.yaoyu status
OPENXKX_DIR=/path/to/account python3 -m quests.yaoyu plan
OPENXKX_DIR=/path/to/account python3 -m quests.yaoyu run --dry-run
OPENXKX_DIR=/path/to/account python3 -m quests.yaoyu run
```

## 全真帮工 `quests/quanzhen_banggong.py`

重阳宫「宫门」的杂役道人（`Zayi daoren`）新手任务。依据顾清和 2026-12-29 10:41–17:53 实测，共完成 9 轮；之后再接任务时杂役道人说「你的经验够多了，去别处看看吧。」

1. 在宫门 `ask zayi daoren about job`（只写 `ask zayi` 会回复「这里没有这个人。」）。任务是把山下石阶到宫门的一段路扫干净，第一次会给一把大扫把。
2. 先 `wield da saoba`，否则 `sao` 回复「什么？」。宫门 `sd` 下石阶。石阶共 7 段，下行 `s;sd;sd;se;s;se`，再 `se` 就是西村口。上行从西村口 `nw;nw;n;nw;nu;nu;n;nu` 回宫门。各段都叫「石阶」，脚本靠出口组合区分。
3. 每段反复 `sao`，直到「这里已经被打扫的一尘不染了。」清扫中移动会提示「你的动作还没有完成，不能移动。」
4. 扫完后沿上行路线逐段复核回到宫门，回到宫门时自动结算：「这么快就打扫完了？后生可畏啊。」奖励经验、潜能等。
5. 食物或饮水低于 120 时，从宫门 `n;n;e;e;n` 到斋堂 `zuo`，实测食物和饮水都回到 320；灶房 `drink` 实测无效。

未实测：已接任务但身上没有大扫把时如何补领。脚本遇到这种情况会停下。脚本也不会自动从别处赶到全真，要求人已经在宫门、石阶或西村口。

```bash
OPENXKX_DIR=/path/to/account python3 -m quests.quanzhen_banggong status
OPENXKX_DIR=/path/to/account python3 -m quests.quanzhen_banggong plan
OPENXKX_DIR=/path/to/account python3 -m quests.quanzhen_banggong run --rounds 1 --max-minutes 90
```

## 新手山庄 `quests/newbie_village.py`

柳秀山庄新手村主线。依据顾清和 2026-12-29 09:59–10:32 实测。脚本每次读 `jq` 判断当前阶段，再执行该阶段实测用过的指令，所以可以从中途接着跑。

主线：未明谷吃喝、探索、`climb up` 出谷 → 山庄大门 `knock gate`、`ask ya huan about 葫芦`、再次 `knock gate` → 正厅 `give hulu to you kunyi`，依次问 here、name、葫芦、闯荡江湖 → `follow a shu`，男浴室 `remove all`、`bath` → 尚武堂 `fight wu shi`，东厢房 `sleep` → 票号 `qu 1 gold`，药铺买金创药并吃下 → `bai wu shi`，替武师买钢剑、烧刀子，再买食盒、鸡腿并 `put jitui in shi he` → 九项功夫学到 5 级，逐条 `jifa`（连续太快会提示「你正忙着呢」），`bei taiyi-zhang`，再次比武 → `lian sword 1` 领悟八方风雨 → 未明谷树林 `kill lao hu` 并 `perform sword.bafang` → 藏书阁读《江湖掌故》 → `walk xzl` 到杏子林 → `changegift` → `chat* bye you` → `qq* visit` → 车马行 `gu <dest>`，`qu <dest>` 两次，到站 `xia`。

坑点：

- 从庄内出大门，长廊向南要先 `open gate`；从外面进庄用 `knock gate`。
- 第一次杀虎时没有先 `kill lao hu`，被老虎打晕，醒来在东厢房。脚本会先 `kill lao hu`。
- `changegift` 只能用一次，必须用 `--gift` 显式给出六项属性，否则脚本停在杏子林。
- `chat* bye you` 和 `qq* visit` 是任务指定的动作，脚本只在这两个阶段发送；其他发言指令一律拒绝。
- 出村检查点：下车后的房间不再属于柳秀山庄（顾清和实测去长安，落在三秦客栈），并检查身上是否有路引。

未实测：女性角色的浴室流程；学习时精神不足的提示；长安以外目的地的下车房间。

```bash
OPENXKX_DIR=/path/to/account python3 -m quests.newbie_village status
OPENXKX_DIR=/path/to/account python3 -m quests.newbie_village plan
OPENXKX_DIR=/path/to/account python3 -m quests.newbie_village run --gift "22 20 22 16 30 20" --dest changan
```

## 武当天柱峰下自由采气 `menpai/wudang/free_caiqi.py`

依据 2026-12-31 13:32（北京时间）更新的 Wiki [门派任务](https://pkuxkx.net/wiki/task/menpai)：没有采气任务时，子午时辰也可以采气，增加道家养生术，但不领门派任务奖励。该脚本只做自由采气，不询问冲虚道长，不接侠客任务，不消耗潜能。

- 从武当东侧休息客房出发，经后门、南天门、乌鸦岭到天柱峰下；每一步核对房间，三段同名山路按出口区分。启动前需要气血、精神至少 80%，食物和饮水至少 40%。
- 非午夜、正午时默认留在原地；`--wait-minutes N` 可等待。加 `--wait-at-peak` 会先走到天柱峰下再等。采气完成后原路返回客房。
- 遇到停止文件 `free_caiqi.stop`、SIGTERM/SIGINT 或超时时返回客房；游戏要求验证时立即停止。运行期间持有该角色的 `sustain.lock`，日志为 `free_caiqi.log`。

```bash
export OPENXKX_DIR=/path/to/account
python3 -m menpai.wudang.free_caiqi status
python3 -m menpai.wudang.free_caiqi run --max-minutes 20
python3 -m menpai.wudang.free_caiqi run --wait-at-peak --wait-minutes 10 --max-minutes 14
python3 -m menpai.wudang.free_caiqi home
```

2026-12-31 14:35（北京时间）实测一轮：一位 18 岁武当弟子的道家养生术从 83.76 升至 83.84，最大内力 1150 → 1153，最大精力 1161 → 1162，经验和潜能均未变化。之前的内力和精力已显示达到瓶颈，自由采气仍略有增加。旧 Wiki 描述的从后门进入密林的随机迷宫，与实测经南天门的路线不同。
