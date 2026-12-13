# firstmate-lite 使用说明

firstmate-lite 是专为 Orca 做的轻量化 Firstmate：保留 Firstmate 的监督习惯（scout/ship 分类、交付模式、未经 captain 明确同意不合并、不清理未落地成果、只汇报结果而非机制），把派工、工作树、回执、唤醒、ask/reply 全部交给 Orca 自己的 orchestration。目标是 Firstmate + Orca 覆盖原 Firstmate 的全部功能，而常驻上下文小一个数量级（见 [SIZES.md](SIZES.md)）。

## 结构一览

| 位置 | 作用 |
| --- | --- |
| `home/AGENTS.md`（`CLAUDE.md` = `@AGENTS.md`） | 常驻契约，约 3 KB。claude、codex、agy 都原生读取，不依赖任何 Hook。 |
| `skills/firstmate-lite` | 按需手册：派工简报、验收落地、恢复。只在主管会话里触发。 |
| `skills/{stow,bearings,ahoy,quiet,afk,lavish-url,update-lite}` | 七个薄命令 skill。Claude Code 用 `/stow`，Codex 用 `$stow`。描述限定只在 firstmate-lite 主管会话触发，不会劫持普通会话。 |
| `bin/fml` | 启动脚本：选主管目录、每个目录一把会话锁、`fml context` 打印私有上下文（含 `SESSION:` 行：持锁，或 READ-ONLY——无锁的普通会话不得派发）、启动 claude/codex/agy，并随会话启动一个常驻的“停滞监听”。`bin/fml-guard.py`（`fml hook <事件>`）是钩子后端：必须发生的动作由代码强制，不靠主管自觉（见 MAPPING.md 的“Deterministic guarantees”表）。Orca 没有主管会话互斥、也没有“经过时间”事件，所以留下它。 |
| `install.sh` | 幂等安装：skill 只链接进主管目录（`.claude/skills` 给 Claude，`.agents/skills` 给 Codex、agy、Gemini CLI），`fml` 链接到 `~/.local/bin`，并准备主管目录。支持 `--dry-run`、`--uninstall`。`fml lock status` 对已退出会话的锁显示 `unlocked`（下次启动照常回收）。 |
| `home/data.example/` | 私有数据模板（captain.md、backlog.md、learnings.md）。真实 `data/` 在主管目录里，被 gitignore，不进仓库。 |
| `docs/MAPPING.md` | Firstmate 每个能力（AGENTS.md 各节、30 个 skill、bin 脚本族）对应保留、交给 Orca 还是舍弃，附一句理由。 |
| `source.json` | 上游基线 SHA。`/update-lite` 用它加 MAPPING.md 评审 Firstmate 上游变化。 |
| `orca-plugin/fml-button` | 可选：Orca 状态栏一个“Supervisor”按钮。原地安装后可在 Orca 设置里从当前仓库注册。 |

## 日常使用

1. 在 Orca 里打开主管目录（用 `fml home` 查看）的终端。信任项目钩子后，直接运行 `claude`、`codex --no-daemon` 或 `agy`。SessionStart 会在显示上下文前自动取锁，第二个会话保持只读。持锁进程退出后，新会话可自动接管。也可继续用 `fml claude`、`fml codex` 或 `fml agy`，启动器遇到活动锁会以退出码 75 拒绝启动。
2. 直接说要做什么。项目就是你在对话里点名的那个，不再区分“全局 PM”和“项目 PM”。主管自己不改项目，只派 Orca Worker。
3. 命令：`/stow` 保存决定与在途事项；`/bearings` 看实况（待你决定 / 最近完成 / 进行中 / 接下来）；`/ahoy` 复盘刚才对话；`/quiet` 压缩汇报；`/afk` 离席并在回来时简报；`/lavish-url <url>` 把网页做成可批注快照；`/update-lite` 更新本安装并评审 Firstmate 上游。
4. 个人偏好（简体中文回复、称呼 captain、每个项目的交付模式与 yolo）写在主管目录的 `data/captain.md`，由 `/stow` 维护。这个文件不在仓库里。

## 安装（由 firstmate 在合并后执行）

```sh
./install.sh --home "$PWD" --dry-run
./install.sh --home "$PWD"
```

安装器链接技能和启动器，维护合约、钩子和权限规则的副本，绝不覆盖已有的 `data/`。遇到冲突会报告并跳过（退出码 3）。原地更新按 [update-lite](../skills/update-lite/SKILL.md) 先快进仓库再安装。
卸载：`./install.sh --home "$PWD" --uninstall`（不会删除 `data/`、`state/`）。已在运行的会话不会自动换上新规则，更新后重启 `fml`。

## 几点说明

- Claude 和 Codex 的 SessionStart 钩子注入 `fml context`，其他钩子负责拦截和记录操作。
- agy 首次启动时，先审核 `.agents/hooks.json` 并在客户端信任主管目录。安装器不会代写用户级信任设置。SessionStart 会尝试取锁并注入上下文，PreToolUse 检查命令和原生子代理调用，Stop 检查监听进程。agy 没有安装记录用户指令和派发的两类钩子，需自行核对待办。实测范围见 [TESTS.md](TESTS.md#sessionstart-probes)。
- 首次使用 Codex 时，先确认 `fml` 在 PATH 上，自定义目录须导出 `FML_HOME`。
  在 Orca 终端运行 `fml codex -- --model gpt-6.3-astra`，核对并信任主管目录和 `.codex/hooks.json` 的六条命令（五类事件），再重启一次。
  用 `/hooks` 确认它们已启用，更新命令后重新审核。
  跳过审核会失去自动注入、拦截和记录，直接运行 `codex exec` 也不能代替首次信任。
  直接运行 `codex` 时，若钩子能沿父进程链找到独立的 Codex 会话，就会自动取锁。共享后台服务可同时服务多个会话，钩子无法据此识别独立会话的 PID，会保持只读。`fml codex` 会自动加 `--no-daemon`。
  macOS Seatbelt 限制 `ps` 或 `kill -0` 时，守卫会用 `proc_pidinfo` 逐级核对父进程和持锁进程的存活状态。持锁的独立 Codex 会话和 `fml codex` 均可直接在沙箱内运行 `fml context`、`fml hold`、`fml answer` 和 `fml inbox reply`。其他会话或独立 worker 复制锁内容、设置环境变量也无法通过核验。持锁进程退出或身份无法验证时，写操作会被拒绝。
- skill 只在主管目录内可见（项目级），不会写入 `~/.agents`、`~/.claude`、`~/.codex`、`~/.gemini` 的用户级目录，所以你日常用的原 Firstmate 主目录里的 `/stow`、`/bearings` 等不受影响，普通仓库里也看不到它们。各客户端的发现位置已对照官方文档核实：Claude 读 `.claude/skills`；Codex、agy、Gemini CLI 读 `.agents/skills`。agy 的 `.gemini/skills` 只是用户级位置，不是工作区位置，因此不创建。
- 契约文件：`AGENTS.md` 在主管目录里是一份真实文件，不是指向仓库的符号链接（Claude 等客户端拒绝加载工作目录之外的 `@AGENTS.md`）。`install.sh` 复制并在 `<home>/.fml-managed` 记录 sha256；`fml` 每次启动时若仓库副本更新且主管目录里的文件仍是安装器原样，就自动刷新；若你手改过，则只警告、不覆盖。skill 仍是符号链接。
- 权限：`<home>/.claude/settings.json` 带一份窄白名单——只允许 Edit/Write 本目录的 `data/**`、`state/**`，以及 skill 用到的只读命令（`fml context`、`fml lock status`、`orca orchestration run-current|run-show|run-list|task-list|worker-list|worker-show|worker-read|gate-list|dispatch-show`、`orca repo list`、`orca status`、`orca skills get`）。派发、停止、回复等写动词不在其中，仍需批准。`install.sh` 只在该文件仍是旧版安装器原样时才升级它，否则警告。
- Codex 在受信目录默认的 `workspace-write` 下可以写入 `data/`、`state/`，也可读取项目和技能引用。
  `.codex/rules/fml.rules` 仅允许列出的 Orca 只读查询在沙箱外执行，建议单独运行查询。
  派发、收取消息和回复等操作仍可能要求批准。
  安装器保留手改规则，不改用户级 Codex 配置。
- 只有一个监听，且不靠主管去装：Orca 在 Worker 完成、提问、升级（worker 丢失/退出）以及 worker 停在权限/人工提示上时唤醒主管（已实测，见 [TESTS.md](TESTS.md)），主管不轮询。其中一个缺口是“worker 活着但长时间没动静”：Orca 没有这个事件，所以 `fml` 启动主管时自己拉起一个脱离终端的监听（任何 harness 都适用）：它读本会话和待办记录中的 Orca run，自己发现所有未结束的派发，某个派发超过 `FML_STALL_SECS`（默认 600 秒）没有动静就向主管自己的 Orca 终端键入一行 `[fml watch]`，由主管读 `worker-show` 判断（健康的长等待保持沉默）；主管进程一退出它就退出，重启 `fml` 会拉起新的、自动接管已有派发。Claude、Codex 和 agy 的 SessionStart 钩子会为持锁会话启动监听，Stop 钩子会重启已退出的监听。
- Claude 和 Codex 的钩子强制规则（[实测范围](TESTS.md#live-codex-verification)）：无锁会话不能派发/指挥/落地/清理；主管不能编辑项目或自己的合约文件（例外只能由船长自己运行 `! fml allow-edit <绝对路径>`）；主管不能运行改变状态的 git/gh；落地指令（单行 `Land ...`）离席时一律拒绝，非 `yolo` 项目需 24 小时内最近一条点名该分支、PR 号（`PR2`/`PR 2`/`PR #2`/`#2`）或 PR URL 的船长消息里包含未被否定的合并动词（`合并`/`并入`/`merge`/`land`，允许附带其他说明，`state/captain-log.md` 由钩子记录），并实时执行 `fml verify ready`；每次 `worker-start` 由钩子写入 `data/backlog.md`；`orca worktree rm` 只允许干净且满足以下任一条件的工作树：HEAD 已并入本地 `main`/`master`、可达非 `no-mistakes` 镜像的远程跟踪分支，或匹配/包含于 `origin` 上已合入 PR 的 `headRefOid`（查询出错一律拒绝），`--force` 一律拒绝。
- `/lavish-url` 同样没有后台接收，批注要在主管会话里交回。
- 卸载原地安装时，在仓库根目录运行 `./install.sh --home "$PWD" --uninstall`，保留私有数据。
- 信任目录：Claude 只有在目录被信任后才会应用项目白名单（`settings.json` 的 `permissions.allow`）。第一次交互式运行 `fml` 时，Claude 会询问是否信任该文件夹，选信任一次即可；在此之前，无头运行（`fml -- -p ...`）会忽略白名单（日志里会出现 “Ignoring ... permissions.allow entries”）。`install.sh` 不会去写 `~/.claude.json`，请先交互式启动一次 `fml` 完成信任。
- 项目克隆的只读权限：`fml` 启动 Claude 前，会把 `data/captain.md` 里 `## Projects` 表每行第一列的绝对路径，以及 `## Read access` 下形如 `- /绝对路径` 的行，写进 `<home>/.claude/settings.local.json` 的 `permissions.additionalDirectories`（只写已存在的目录）。这样主管能只读地打开这些克隆来核对 worker 的证据；编辑仍需批准，硬规则 1 依然禁止主管自己改项目，白名单也不会放行 `data/**`、`state/**` 之外的 Edit。该文件由 `fml` 生成并记录哈希；你手写的 `settings.local.json` 不会被覆盖（只警告）。
- `data/captain.md` 的过长保护：`fml context` 最多输出前 14000 字节；超出时一定会补印 `## Projects` 表，避免主管看不到项目绝对路径。

## 离线留言和待办

- `fml inbox note "内容"` 供会话外留言，`fml inbox receipts` 查看回复。
- 主管用 `fml inbox list` 和 `fml inbox reply ID "答复"` 处理留言。
- `fml hold ID "问题" --until YYYY-MM-DD` 延期至本地日期，省略日期即立即显示。
- `fml answer ID "原话"` 结束问题，仍有工作时加 `--release` 转回进行中。
- 启动时待决定和进行中各显示最多 4800 字节的记录，超长请打开原文件。
- 详见[派工](../skills/firstmate-lite/references/dispatch.md)、[落地校验](../skills/firstmate-lite/references/landing.md)和[能力边界](PARITY.md)。
