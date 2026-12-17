# firstmate-lite 使用说明

firstmate-lite 是专为 Orca 做的轻量化 Firstmate：保留 Firstmate 的监督习惯（scout/ship 分类、交付模式、未经 captain 明确同意不合并、不清理未落地成果、只汇报结果而非机制），把派工、工作树、回执、唤醒、ask/reply 全部交给 Orca 自己的 orchestration。目标是 Firstmate + Orca 覆盖原 Firstmate 的全部功能，而常驻上下文小一个数量级（见 [SIZES.md](SIZES.md)）。

## 结构一览

| 位置 | 作用 |
| --- | --- |
| `home/AGENTS.md`（`CLAUDE.md` = `@AGENTS.md`） | 常驻契约，约 3 KB。claude、codex、agy 都原生读取，不依赖任何 Hook。 |
| `skills/firstmate-lite` | 按需手册：派工简报、验收落地、恢复。只在主管会话里触发。 |
| `skills/{stow,bearings,ahoy,quiet,afk,lavish-url,update-lite}` | 七个薄命令 skill。Claude Code 用 `/stow`，Codex 用 `$stow`。描述限定只在 firstmate-lite 主管会话触发，不会劫持普通会话。 |
| `bin/fml` | 启动脚本：选主管目录、每个目录一把会话锁、`fml context` 打印 Tier0 私有上下文（静态偏好与项目索引在前，动态锁/模式/恢复标记在后，自有启动载荷 <= 10,000 字节）、`fml brief build\|verify`（规则块注入与校验）、`fml migrate --dry-run\|--apply\|--rollback`（显式无损迁移与回滚）、启动 claude/codex/agy，并随会话启动停滞监听。`bin/fml-guard.py`、`bin/fml_rules.py`、`bin/fml_memory.py` 承担钩子、规则闭环与分层记忆逻辑。 |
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
- agy 首次启动时，先审核 `.agents/hooks.json` 并在客户端信任主管目录。安装器不会代写用户级信任设置。SessionStart 会尝试取锁并注入上下文，PreToolUse 检查命令和原生子代理调用，Stop 检查监听进程。agy 没有安装记录派发的钩子，需自行核对待办。实测范围见 [TESTS.md](TESTS.md#sessionstart-probes)。
- 首次使用 Codex 时，先确认 `fml` 在 PATH 上，自定义目录须导出 `FML_HOME`。
  在 Orca 终端运行 `fml codex -- --model gpt-6.3-astra`，核对并信任主管目录和 `.codex/hooks.json` 的五条命令（四类事件），再重启一次。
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
- `fml status` 只读查询已记录的 Run 和已验证绑定的当前 Run，覆盖不完整时保留任务。
  只有 `supervision=managed` 才预期自动唤醒，其他模式需明确授权人工监督，在下次交互推进。
  通过 `fml cli` 查看会话选定的程序路径；裸 `orca` 解析到同一路径时直接使用以保留只读授权，不一致时 `fml context` 提示能力降级，改用带引号的路径并接受审批。Linux 外部终端禁止执行裸 `orca`。
  监听默认每 60 秒检查一次，仅有可靠证据表明停滞达到 600 秒才提示，连续两次同类查询失败只通知一次。
- Claude 和 Codex 的钩子强制规则（[实测范围](TESTS.md#live-codex-verification)）：无锁会话不能派发/指挥/落地/清理；主管不能编辑项目或自己的合约文件（例外只能由船长自己运行 `! fml allow-edit <绝对路径>`）；主管不能运行改变状态的 git/gh；落地指令（单行 `Land ...`）实时执行 `fml verify ready` 核验准确提交与绿灯状态，离席（`state/afk.md` 存在）时拒绝 `local-only` 落地但放行绿灯 PR 供主管按离席原话判断；钩子不解析或扫描船长原话和简报文本（不写 `state/captain-log.md`），是否构成明确批准由主管按硬规则 2 判断（与原版 Firstmate 一致）；每次 `worker-start` 由钩子写入 `data/backlog.md`；钩子拒绝自动删除工作树。
  交付证据与释放顺序见 [保留与释放](../skills/firstmate-lite/references/landing.md#retention-and-release)。
- `/lavish-url` 同样没有后台接收，批注要在主管会话里交回。
- 卸载原地安装时，在仓库根目录运行 `./install.sh --home "$PWD" --uninstall`，保留私有数据。
- 信任目录：Claude 只有在目录被信任后才会应用项目白名单（`settings.json` 的 `permissions.allow`）。第一次交互式运行 `fml` 时，Claude 会询问是否信任该文件夹，选信任一次即可；在此之前，无头运行（`fml -- -p ...`）会忽略白名单（日志里会出现 “Ignoring ... permissions.allow entries”）。`install.sh` 不会去写 `~/.claude.json`，请先交互式启动一次 `fml` 完成信任。
- 项目克隆的只读权限：`fml` 启动 Claude 前，会按单一权威源读取项目表（已迁移时只读 `data/projects.md`，未迁移时读 `data/captain.md`）里的绝对路径与 `## Read access` 行，写进 `<home>/.claude/settings.local.json` 的 `permissions.additionalDirectories`（只写已存在的目录）。这样主管能只读地打开这些克隆来核对 worker 的证据；编辑仍需批准，硬规则 1 依然禁止主管自己改项目，白名单也不会放行 `data/**`、`state/**` 之外的 Edit。该文件由 `fml` 生成并记录哈希；你手写的 `settings.local.json` 不会被覆盖（只警告）。
- 三层记忆与 10KB 启动预算：`fml context` 只输出 Tier0（稳定偏好与项目索引在前，动态 `SESSION:`/`supervision=`/`Tier2 recovery:`/`MODE` 在后），采用 UTF-8 字符安全截断，不再把完整待办或 `data/learnings.md` 倾倒进启动上下文，也不截断任何强制规则。`data/backlog.md` 损坏或不可读时输出 `recovery_required=unknown`，绝不误报“无在途任务”。
- 规则闭环：`fml brief build` / `fml brief verify` 与 PreToolUse 钩子在 `worker-start`、`task-create`（含 DAG `--deps`）、`dispatch`（含 `--inject`）、scout 升级、续派与改范围路径上逐字节校验全局规则（`data/rules.md`）和项目规则（`data/projects/<slug>/rules.md`）；只有显式声明 `rules=none` 才允许空规则，缺文件或符号链接越界一律 fail-closed。
- 显式迁移与回滚：已有 `data/captain.md` 可继续兼容运行；准备好拆分时在终端运行 `fml migrate --dry-run` 预览拆分计划、哈希与冲突，确认无其他活动主管后运行 `fml migrate --apply`（先写入权限为 `0700`/`0600` 的 `state/backups/migrate-...` 备份，再 staging 校验并原子切换，绝不删除原 `data/captain.md`）；需要回退时运行 `fml migrate --rollback [--backup DIR]`（若迁移后手改过文件会拒绝覆盖，需人工核对或显式 `--force`）。主管会话内钩子会拒绝 `fml migrate --apply` 与 `--rollback`。
- Orca 指南按需加载：会话开始按当前 Orca 版本读取一次精简指南，细节用 `--reference` 按需获取；仅在 Orca 升级、可执行路径变化、上下文压缩或重启后重新加载。

## 离线留言和待办

- `fml inbox note "内容"` 供会话外留言，`fml inbox receipts` 查看回复。
- 主管用 `fml inbox list` 和 `fml inbox reply ID "答复"` 处理留言。
- `fml hold ID "问题" --until YYYY-MM-DD` 延期至本地日期，省略日期即立即显示。
- `fml answer ID "原话"` 结束问题，仍有工作时加 `--release` 转回进行中。
- 启动时 `fml context` 仅给出 Tier2 恢复摘要（在途/待决定/离线留言计数与 `recovery_required` 标志）；存在在途、待决定、离席或未知状态时请打开 `data/backlog.md` 或 `state/afk.md` 全文核对。
- 权限边界与威胁模型：普通模式是面向受信用户的防误操作守卫（契约 + 钩子 + `bin/fml-guard.py`），不是针对恶意 Agent 的安全沙箱。运行 `fml security [--json]` 可查看各端边界：当前 `claude`、`codex`、`agy`、`gemini` 全部诚实报告 `STRICT_UNAVAILABLE`，`fml --strict` 会直接以退出码 2 拒绝而不会静默降级。同用户 `chmod` 不算隔离，未通过全部 T9 负向实测前不会删除守卫中的 Shell 检查。钩子在缺少 `fml`、`python3` 或载荷损坏时会显式报错，不再静默跳过。
- 详见[派工](../skills/firstmate-lite/references/dispatch.md)、[落地校验](../skills/firstmate-lite/references/landing.md)和[能力边界](PARITY.md)。
