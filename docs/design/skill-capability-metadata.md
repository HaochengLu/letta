# Skill 可选 capability metadata — 架构与落地说明

本文档面向：在提交「为 skills 增加可选 capability metadata」类 PR 之前，对齐 **Letta 仓库内 skill 的真实数据流**、给出 **最小侵入的架构分层**、说明 **高效实现方式** 与 **主要坑位**。可与 issue 正文一并作为设计评审材料。

**Phase 1 规范（可执行）：** [`docs/spec/skill-capability-v1.md`](../spec/skill-capability-v1.md) · **发现逻辑（代码）：** `letta/skill_capability_discovery.py`

---

## 1. 目标与边界

### 1.1 要解决什么

- **说明型 skill**（`SKILL.md` + 资源文件）教 agent「怎么做」。
- **已验证 workflow** 还需要一份 **机器可读、稳定的契约**：入口命令、输入输出、前置条件等，减少每次任务里重复探索仓库与推断命令的成本。

### 1.2 刻意不解决什么（第一版）

- **不在 Letta Server 内自动执行** `entrypoint`（沙箱里跑任意 shell 属于安全与产品边界问题，且与 Letta Code / 本地 CLI 的执行环境强相关）。
- **不把 capability 自动注册成真正的 OpenAPI Tool**（那是另一套生命周期：权限、schema、版本、审计）。

第一版的价值应是：**可发现、可校验、可注入上下文** 的元数据；执行仍由 agent 通过现有工具（如终端）完成，但规划成本下降。

### 1.3 推荐落地顺序

| 阶段 | 内容 | 理由 |
|------|------|------|
| **Phase 1** | **Level A：仅约定 + 客户端/提示词** | 零服务端风险；先用真实仓库验证字段是否够用、命名是否稳定，再固化到协议里。 |
| **Phase 2** | 规范冻结：`$schema`、候选文件名次序、命名空间键 | 把「发现算法」写进规范而非散落在各 PR 的 if 分支里。 |
| **Phase 3** | Level B 或 C（服务端 ingest） | 仅在规范稳定后合并进 sync，避免 Postgres `metadata` 里堆积试错格式。 |
| **Phase 4** | Level D（Tool/MCP） | 与执行面、权限模型绑定，独立里程碑。 |

下文第 4 节按 **侵入性** 介绍 Level A–D；**实施上应以 Phase 1（Level A）为默认起点**。

---

## 2. 现状：本仓库里 skill 实际如何流动

理解下面三条路径，才能判断「改哪里最小、会不会误伤」。

### 2.1 Agent File（JSON export）里的 `SkillSchema`

`SkillSchema` 描述的是「打包进 agent 文件」的技能：**`name`、可选 `files`（路径 → 文本内容，且须含 `SKILL.md`）、可选 `source_url`**。校验逻辑要求：`files` 与 `source_url` 至少其一，若有 `files` 则必须包含 `SKILL.md`。

```370:398:letta/schemas/agent_file.py
class SkillSchema(BaseModel):
    """Skill schema for agent files.

    Skills are folders of instructions, scripts, and resources that agents can load.
    Either files (with SKILL.md) or source_url must be provided:
    - files with SKILL.md: inline skill content
    - source_url: reference to resolve later (e.g., 'letta:slack')
    - both: inline content with provenance tracking
    """

    name: str = Field(..., description="Skill name, also serves as unique identifier (e.g., 'slack', 'pdf')")
    files: Optional[Dict[str, str]] = Field(
        default=None,
        description="Skill files as path -> content mapping. Must include 'SKILL.md' key if provided.",
    )
    source_url: Optional[str] = Field(
        default=None,
        description="Source URL for skill resolution (e.g., 'letta:slack', 'anthropic:pdf', 'owner/repo/path')",
    )

    @model_validator(mode="after")
    def check_files_or_source_url(self) -> "SkillSchema":
        """Ensure either files (with SKILL.md) or source_url is provided."""
        has_files = self.files and "SKILL.md" in self.files
        has_source_url = self.source_url is not None

        if not has_files and not has_source_url:
            raise ValueError("Either files (with 'SKILL.md') or source_url must be provided")
        return self
```

导出时 skills 由客户端解析后作为 `SkillSchema` 列表附上；**import 路径对 skills 的专门处理很少**（当前核心仍是 agents/blocks/tools 等）。因此：**侧车元数据文件若要进「可移植的 agent 包」，需要扩展 `files` 里允许的路径键（例如 `skill.yaml`），并在文档/客户端约定中写清楚**。

### 2.2 Git / memfs：只有 `skills/{name}/SKILL.md` 会镜像成 memory block

路径规则在 `memory_block_label_from_markdown_path`：**仅** `skills/<skill_name>/SKILL.md` 映射到 block label `skills/<skill_name>`；**同一目录下其它 `.md` 不会作为独立 block 同步**（避免爆炸式 block 数量）。

```11:29:letta/services/memory_repo/path_mapping.py
def memory_block_label_from_markdown_path(path: str) -> str | None:
    """Return block label for a syncable markdown path, else None.

    Rules:
    - Non-`.md` files are ignored.
    - `skills/{skill_name}/SKILL.md` -> `skills/{skill_name}`
    - Other `skills/**` markdown files are ignored.
    - All other markdown files map to `path[:-3]`.
    """
    if not path.endswith(".md"):
        return None

    if path.startswith("skills/"):
        parts = path.split("/")
        if len(parts) == 3 and parts[0] == "skills" and parts[1] and parts[2] == "SKILL.md":
            return f"skills/{parts[1]}"
        return None

    return path[:-3]
```

Post-push 同步时，对每个可同步的 markdown 路径调用 `parse_block_markdown`，把 **description / read_only / metadata** 等写入 Postgres 中的 block。

```126:149:letta/server/rest_api/routers/v1/git_http.py
    for file_path, content in files.items():
        if not _is_syncable_block_markdown_path(file_path):
            continue

        label = memory_block_label_from_markdown_path(file_path)
        if label is None:
            continue
        expected_labels.add(label)

        # Parse frontmatter to extract metadata alongside value
        parsed = parse_block_markdown(content)

        try:
            await _server_instance.block_manager._sync_block_to_postgres(
                agent_id=agent_id,
                label=label,
                value=parsed["value"],
                actor=actor,
                description=parsed.get("description"),
                limit=parsed.get("limit"),
                read_only=parsed.get("read_only"),
                metadata=parsed.get("metadata"),
            )
```

**推论**：`skill.yaml` / `capability.json` **不会**被现有规则当成独立 block；若要进入「服务端可见的结构化字段」，必须 **显式合并进某条同步路径**（见第 4 节）。

### 2.3 编译进上下文的「技能目录树」

`MemoryObject` 在渲染 `<memory_filesystem>` 时，对 `skills/` 做了 **折叠展示**：每个 skill 一行，附带 block 的 `description` 首行。这是 agent **发现** skill 的主要入口之一。

```292:324:letta/schemas/memory.py
        def _render_tree(node: dict, prefix: str = "", in_system: bool = False, path_parts: tuple[str, ...] = ()):
            # Render skills/ as concise top-level entries only, using both
            # current (`skills/<name>`) and legacy (`skills/<name>/SKILL`) labels.
            if path_parts == ("skills",):
                skill_entries: list[tuple[str, str]] = []
                for name, val in node.items():
                    if name == LEAF_KEY:
                        continue

                    block = None
                    if isinstance(val, dict):
                        legacy_skill_block = val.get("SKILL")
                        if legacy_skill_block is not None and not isinstance(legacy_skill_block, dict):
                            block = legacy_skill_block
                        elif LEAF_KEY in val and not isinstance(val[LEAF_KEY], dict):
                            block = val[LEAF_KEY]
                    else:
                        block = val

                    if block is None:
                        continue

                    desc = getattr(block, "description", None)
                    desc_line = (desc or "").strip().split("\n")[0].strip()
                    skill_entries.append((name, desc_line))

                skill_entries.sort(key=lambda e: e[0])
                for i, (name, desc_line) in enumerate(skill_entries):
                    is_last = i == len(skill_entries) - 1
                    connector = "└── " if is_last else "├── "
                    desc_suffix = f" ({desc_line})" if desc_line else ""
                    s.write(f"{prefix}{connector}{name}{desc_suffix}\n")
                return
```

若要表达「此 skill 带 capability」，可以在 **不破坏树形 UX** 的前提下，用 **后缀标记** 或 **description 约定**（见 4.2），或仅在 **加载 skill 后** 由侧车文件提供细节（见 4.1）。

---

## 3. 提议的数据模型（第一版保持极小）

与 issue 一致，建议 **固定顶层 discriminant**，避免与未来其它 skill 扩展混淆：

```yaml
kind: capability   # 或 type: capability；二选一并写死文档
name: db-migration
version: 1          # 可选；利于演进
summary: 运行本地数据库迁移的已验证流程
entrypoint:
  type: shell
  path: scripts/run_migration.sh   # 路径基准（仓库根 vs skill 目录）由规范枚举，建议支持显式 working_directory 字段以便扩展
inputs:
  - name: environment
    type: string
    required: true
outputs:
  - name: migration_report
    type: file
preconditions:
  - postgres running
  - env file present
```

**与 `SKILL.md` 的关系**：

- `SKILL.md`：叙事、边界情况、人工运维说明、链接到 `references/`。
- 侧车文件：结构化契约；**人类仍可只读 SKILL.md**，工具与 agent 优先读侧车做规划。

**侧车文件：用「发现算法」代替单文件名硬编码**

行业上更稳妥的做法是 **文档化一套可扩展的发现规则**，实现里只实现这套规则（或从配置读取候选列表），而不是在代码里写死 `skill.yaml` 一个字符串：

1. **显式指针（最高优先级）**  
   在 `SKILL.md` 的 YAML frontmatter 中增加可选字段，例如 `letta_capability_ref:` 或更通用的 `capability_manifest:`，值为 **相对于 skill 目录或仓库根的路径**（规范里二选一并写明）。  
   优点：团队可选用任意文件名（`capabilities/db.yaml`、厂商分包），**不绑架单一命名**。

2. **Well-known 候选列表（按序尝试）**  
   若无指针，则按 **规范定义的有序列表** 在 skill 目录下查找首个存在的文件，例如：  
   `skill.capability.yaml` → `capability.yaml` → `capability.json`  
   （具体列表以你们发布的 **Letta Skill Capability 规范** 为准；上例仅为说明「有序 fallback」，不必与代码常量一一对应。）

3. **可选 `$schema` 字段**  
   文档体内使用 [`$schema`](https://json-schema.org/draft/2020-12/json-schema-core.html#name-the-schema-keyword)（JSON Schema 生态通用）指向 **版本化的 schema URI**，便于 IDE 补全、CI 校验、以及未来多版本并存。与 OpenAPI / AsyncAPI / VS Code `json.schemas` 等工具链一致。

4. **`kind` / `$id` 判别**  
   顶层保留 `kind: capability`（或 JSON-LD `@type` 思路）用于 **多文档类型共用目录** 时的快速分支，避免误把普通 YAML 当 capability 解析。

**与行业习惯的对齐（便于对外叙事与互操作）**

- **契约形状**：inputs/outputs 与 **JSON Schema property**、OpenAPI **parameter / requestBody**、GitHub Actions **`workflow_dispatch` inputs** 同属「可机读 I/O 描述」问题域；字段命名尽量贴近 JSON Schema 类型名（`string`、`integer`、`boolean`、`*object`）可降低学习成本。  
- **执行描述**：`entrypoint` 可类比 **package.json `scripts`**、**Taskfile**、**Makefile target** —— 元数据只描述「已验证命令入口」，不宣称等价于沙箱内自动执行。  
- **与 MCP/Tool**：MCP tools 带 JSON Schema；capability 侧车可视作 **「仓库内声明的、待用户环境兑现的 workflow 契约」**，与远程 MCP **互补**，避免在 Phase 1 假装成已注册 tool。

---

## 4. 架构分层：四种落地深度

按 **对 Letta core 的侵入性** 从低到高排列。**产品化路径上建议先完整交付 Level A，再考虑 B/C。**

### 4.1 Level A — 仅约定（零服务端改动）【建议 Phase 1 默认】

- 在 skill 目录按 **第 3 节发现算法** 放置 capability 文档（或通过 frontmatter 指针引用），**不**改 Letta Server / git sync。
- Letta Code / 系统提示词约定：在选定某 skill 后，按 **固定顺序** 加载上下文 —— 例如：索引（`skills` block 摘要）→ `SKILL.md` 全文 → **resolve 出的 capability 侧车**（若存在）→ 按需 `references/`。  
  该顺序本身是 **算法**（可写进文档与测试），而非服务端硬编码。
- **优点**：零回归风险；字段与文件名可在真实项目上迭代，**失败成本最低**。  
- **缺点**：元数据 **不会**出现在经 git→Postgres 同步后的 block `metadata` 里；纯依赖 Server API 的客户端 **看不到**结构化 capability，除非再走读文件工具。

**Phase 1 验收侧重**：规范文档、示例 skill、可选 JSON Schema 发布、Letta Code 提示词/行为测试 —— **不要求** `git_http` 或 `path_mapping` 变更。

### 4.2 Level B — 利用现有 `SKILL.md` frontmatter 的 `metadata`（极小服务端改动）

`parse_block_markdown` 已支持把 frontmatter 里的 `metadata` 同步进 block：

```192:194:letta/services/memory_repo/block_markdown.py
    if "metadata" in front:
        result["metadata"] = front["metadata"]
```

可以把 capability **嵌在** `SKILL.md` 的 `metadata.capability` 下，或通过生成步骤 **编译** 进去。  
**优点**：不增路径映射分支；与现有 sync 完全一致。  
**缺点**：违背「侧车文件」的干净分离；大段 YAML 塞进 frontmatter **可读性差**，且可能触碰 block 体积/上下文限制。

### 4.3 Level C — 侧车文件 + 同步时合并（Phase 3，规范稳定后再做）

在 **git post-push 同步** 中，把「解析出的 capability」合并进已有 `skills/{name}` block 的 `metadata`。实现上应避免在路由里散落魔法字符串，建议抽成 **单一模块**（例如 `letta.services.memory_repo.skill_capability`），职责包括：

- **`resolve_capability_path(skill_dir_prefix, files_map) -> str | None`**  
  实现 **与规范一致** 的发现算法：先读 `SKILL.md` frontmatter 中的指针（需在该次 sync 中已解析 SKILL.md），再按 **候选文件名列表** fallback。候选列表来自 **模块级常量或配置**（日后可改为远程 registry），而不是在 `git_http` 内联多个 `if`。

- **`parse_and_validate(raw: str, format: yaml|json) -> dict | None`**  
  用 Pydantic 模型或 `jsonschema` 校验；支持文档内 `$schema` 与内建 schema 版本并行（校验失败策略见第 6 节）。

- **`merge_into_block_metadata(existing: dict, capability: dict) -> dict`**  
  使用 **命名空间键**（例如 `metadata["letta"]["skill_capability"]` 或 `metadata["https://letta.ai/ns/skill_capability#v1"]`）避免与用户自定义 `metadata`、未来其它特性撞车；合并规则写清 **replace vs deep-merge**。

**同步主流程算法（与行业「单遍 / 双遍」取舍）**

- **输入**：`files: dict[path, content]`（与现状相同）。  
- **步骤 1（可选第二遍）**：对所有 `skills/<id>/SKILL.md` 建立 `skill_id -> parsed_frontmatter`；同时可为每个 `skill_id` 调用 `resolve_capability_path`，在 `files` 中 O(1) 取内容。  
- **步骤 2**：与当前一致，按 markdown 路径同步 block；在写入 Postgres 前将 **解析后的 capability dict** 注入 `metadata` 的命名空间键。  
- **复杂度**：仍为 O(|files|)；每个 skill 常数次字典查找；skill 数量远小于文件总数时，**第二遍仅遍历 `skills/*/SKILL.md` 路径集合**，不引入全表索引需求。

**不影响其它 func 的条件**

- 无侧车、无指针、或解析失败时，行为与现在 **完全一致**（或仅多日志）。  
- **不**把侧车路径注册为新 block label，避免 `expected_labels` / detach 逻辑错乱。  
- 服务端 **不执行** `entrypoint`，仅存储与下发结构化元数据（与 1.2 边界一致）。

### 4.4 Level D — 真·可调用对象（长期）

- 注册为 **Tool** 或 **MCP resource**，带 JSON Schema inputs；执行走统一 tool 沙箱与权限。
- 与 issue 的「第一版」解耦；需要单独的安全模型与 UX。

---

## 5. Agent File / `SkillSchema` 与侧车文件

若 capability 只活在 git 仓库里，**export/import JSON** 可能 **不包含** `skill.yaml`，除非：

- 导出时客户端把 `skills/foo/skill.yaml` 放进 `SkillSchema.files`；或
- 扩展 OpenAPI / Fern 描述，明确 **可选附加路径**。

建议在 PR 中同时：

- 更新 **OpenAPI 描述**（`SkillSchema` 的 `files` 字段说明：除 `SKILL.md` 外允许哪些键）。
- 增加 **契约测试**：`files` 含 `skills/...` 相对路径时的序列化/反序列化。

---

## 6. 风险与坑（设计评审必答）

| 主题 | 说明 |
|------|------|
| **双源真相** | `SKILL.md` 与侧车 `entrypoint` 不一致 — 可能漂移。缓解：文档互链；CI 校验；规范声明 **以侧车或 SKILL 谁为准**；指针字段保证「权威 manifest」唯一。 |
| **路径语义** | `entrypoint.path` 相对仓库根还是 skill 目录？跨机器 clone 后是否仍有效？必须在规范里 **二选一并校验前缀**。 |
| **安全** | 元数据若被误信为「已审计」，agent 可能直接执行恶意命令。缓解：文案写清 **未自动执行**；未来若自动执行必须过 hooks / 允许列表。 |
| **解析失败** | YAML 损坏或 schema 不匹配时：建议 **默认不阻塞 sync**（只打日志 + 省略 capability），避免用户 push 失败；或提供 **strict 模式**（企业版）。 |
| **block 大小** | `metadata` 进 Postgres；过大字段影响 API 与 ORM。缓解：限制 capability YAML 大小（如 8–32KB）；超大内容放 `references/` 仅保留 URI。 |
| **与 Tools/MCP 重叠** | 高频操作最终可能更适合 MCP tool。capability 适合 **项目特有、已在仓库验证** 的流程；与 MCP 是 **互补** 而非重复。 |
| **frontmatter 键** | 仓库内部分 `SKILL.md` 使用 `name` 等 frontmatter；`parse_block_markdown` **只提取** description/limit/read_only/metadata。侧车文件避免依赖「未同步的 frontmatter 键」作为唯一真相。 |

---

## 7. 验收标准（分阶段写进 PR）

**Phase 1（Level A）**

1. **规范**：发布「Capability 发现算法」与最小字段集；含 `$schema`、命名空间、frontmatter 指针字段的说明。  
2. **示例**：至少一个真实或 fixture skill，带侧车 + 可选 CI 校验（`jsonschema` / `check-jsonschema`）。  
3. **客户端**：Letta Code（或等价运行时）在提示词或加载逻辑中实现 **文档化加载顺序**；可加集成测试验证「存在侧车时 planner 更少胡猜命令」（定性即可）。

**Phase 3（Level C，可选后续 PR）**

1. **兼容**：无侧车 / 解析跳过 时，git push 后 block 与现状一致。  
2. **可观测**：解析成功时，`skills/{name}` block 的 `metadata` 在 **约定命名空间键** 下含 capability 对象。  
3. **失败可预期**：非法文档行为符合第 6 节（跳过或 strict）。  
4. **测试**：`resolve_capability_path` 与 post-push 合并逻辑 **单元测试**；避免只在 e2e 里断言硬编码文件名。  
5. **无硬编码蔓延**：候选文件名、命名空间键、版本字段集中在 **单一模块或配置**，`git_http` 只调用高层 API。

---

## 8. 小结

- **更合理的起点是 Level A（Phase 1）**：先在不碰服务端的前提下验证字段与发现规则；避免在 Postgres 里锁定错误格式。  
- **算法上优先规范化「发现 + 校验 + 命名空间」**，用 frontmatter 指针、有序 well-known 列表、`$schema` 与独立 `resolve_*` 模块对齐行业里的契约习惯（JSON Schema、OpenAPI 参数思维），而不是在多处硬编码 `skill.yaml`。  
- **Letta core 若 ingest（Level C）**，宜在规范稳定后做：**双遍或 skill 子集扫描**、O(1) 字典查找、**不新增 block**、**不自动执行 entrypoint**。  
- **自动执行**仍留给 Level D 与 Letta Code / hooks / Tool 体系。

**建议 PR 顺序**：**规范与示例（Phase 1）→ Letta Code 行为** → （可选）**`skill_capability` 模块 + `git_http` 钩子 + 测试（Phase 3）** → OpenAPI/`SkillSchema.files` 说明随 export 需求迭代。
