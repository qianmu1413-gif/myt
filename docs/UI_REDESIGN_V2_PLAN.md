# 魔云腾 UI 重设计方案 V2

日期：2026-04-13
目标：停止“换皮式改色”，改为真正的产品级工作台重设计。

---

## 1. 现状判断

当前前端最大的问题不是颜色，而是骨架。

### 1.1 失败原因

1. 页面仍然沿用旧后台信息架构
   - 顶部说明区
   - 一堆卡片
   - 中间再拼表格 / 列表 / 控件
   - 结果像模板后台，不像专业工作台

2. 组件默认味过重
   - Element Plus 的按钮、输入框、标签、表格痕迹很重
   - 只改配色不会变高级，只会像“深色默认后台”

3. 没有先做母版页
   - 应该先定 3 个核心母版页，再扩到全站
   - 之前是每个页面各自修，导致风格不统一

4. 视觉层级不够克制
   - 卡片过多
   - 边框过多
   - 信息区块切得太碎
   - 视觉重点不明确

5. 路由与页面职责已有混乱
   - 当前 `/dashboard` 实际渲染的是 `AccountWorkbench.vue`
   - 说明“总控台 / 账号工作台 / 高优工作面”这几个概念已经混在一起
   - 如果不先梳理职责，后续页面越做越乱

---

## 2. 新设计方向

### Visual thesis

做成“高密度、低装饰、强秩序”的运营工作台：
深色母板、克制高亮、少卡片、强排版、强选中态。

### Content thesis

所有页面只允许出现这四种结构之一：

1. Command Board：判断与跳转页
2. Workbench：主工作区 + 次上下文
3. Wall：沉浸式设备墙 / 监控墙
4. Data Console：表格 / 筛选 / 详情抽屉页

### Interaction thesis

1. 统一 sticky command bar
2. 统一 active / selected / danger / live 状态系统
3. 统一 drawer / inspector 作为次级上下文
4. 尽量减少弹窗，多用右侧上下文面板

---

## 3. 禁止项

后续重构禁止继续做以下事情：

- 禁止再堆首页式 hero 文案
- 禁止每块信息都套卡片
- 禁止大面积浅色后台 + 深色小卡混搭
- 禁止多个强调色并存
- 禁止把同类统计在一个页面重复出现两次以上
- 禁止“先写页面，再想系统”

---

## 4. 页面职责重组

## 4.1 `/dashboard`

### 新定位
不是“总览宣传页”，而是“今日判断板”。

### 只保留 4 块
1. 今日优先级
2. 链路压强
3. 风险摘要
4. 直接进入高频工作面

### 删除
- 大量重复指标
- 次要列表首屏铺满
- 解释性文案过长

---

## 4.2 `/messages`

### 新定位
三栏 inbox workbench。

### 结构
- 左：账号席位
- 中：会话队列
- 右：消息线程 + 回复器

### 原则
- 这页不要再像 dashboard
- 顶部只保留必要同步与筛选
- 主体是操作区，不是展示区

---

## 4.3 `/streaming`

### 新定位
调度墙。

### 结构
- 顶：主机锁定 / 筛选 / 模式 / 批量动作
- 中：设备墙
- 抽屉：单机接管

### 原则
- 投屏页必须是沉浸式
- 不能有营销式文字块
- 屏幕面积优先给设备墙

---

## 4.4 `/batch-register`

### 新定位
链路启动台。

### 结构
- 顶：当前批次指挥带
- 中左：主步骤区
- 中右：配置摘要 / 上下文
- 下：运行反馈

### 原则
- 像任务编排，不像表单汇总页
- 不要再有大面积容器套容器

---

## 4.5 `/nurturing`

### 新定位
节奏推进台。

### 结构
- 顶：批次入口 + 关键资源状态
- 中：账号选择 / 任务编排
- 右：运行批次与失败原因

### 原则
- 不做“功能卡片广场”
- 强调流程推进与异常定位

---

## 4.6 `/devices` `/accounts` `/tasks` `/backups` `/statistics`

### 统一成 Data Console

统一结构：
- 顶部 command bar
- 中部 table / chart / list 主区
- 右侧 inspector / drawer

### 统一原则
- 表格页不再铺满卡片
- 统计页不再像看板拼贴
- 资源页信息密度提升，但视觉 chrome 降低

---

## 5. 设计系统 V2

## 5.1 色彩

- 主背景：深蓝黑
- 一级文字：高亮白
- 二级文字：低对比灰蓝
- 单一强调色：冷电蓝
- 状态色：绿色 / 黄色 / 红色，仅用于状态，不用于装饰

## 5.2 圆角

- 页面容器：28~32
- 次级区块：18~24
- 控件：12~16
- pill：999

## 5.3 阴影

- 默认少阴影
- 只在浮层、选中态、重点控制区使用

## 5.4 边框

- 常态主要靠分隔线与透明度
- 不再用重边框分割所有模块

## 5.5 字体层级

- H1：44~60
- H2：28~40
- Section title：18~24
- Meta label：11~12 uppercase
- Utility copy：12~14

---

## 6. 母版页

## 6.1 母版 A：Command Board
适用：Dashboard

```text
[Page Title]
[High priority strip]
[Primary actions]
-------------------
[Priority list]   [Risk summary]
[Lane pressure]   [Live feed]
```

## 6.2 母版 B：Workbench
适用：Messages / Nurturing / Register

```text
[Sticky command bar]
---------------------------------
[Main workspace]      [Inspector]
[Main workspace]      [Inspector]
```

## 6.3 母版 C：Wall
适用：Streaming

```text
[Sticky control rail]
[Full wall grid]
[Drawer / takeover panel]
```

## 6.4 母版 D：Data Console
适用：Devices / Accounts / Tasks / Backups / Statistics

```text
[Title + filter bar]
-----------------------
[Table / chart / list]
[Table / chart / list]
[Right inspector optional]
```

---

## 7. 组件系统

必须统一的基础组件：

- AppShellV2
- CommandBar
- SectionTabs
- MetricStrip
- FilterRail
- DataTableShell
- InspectorPanel
- StatusPill
- EmptyState
- ActivityList
- QueueList
- DeviceWallCard
- TimelinePanel

### 原则
如果一个组件只是“为了看起来像设计”，不要保留。
如果它不能提升扫描效率或操作效率，就删。

---

## 8. 实施顺序

### Phase 0：止损
- 暂停继续对所有页面做表面换皮
- 先稳定路由职责
- 明确 `/dashboard` 与 `AccountWorkbench` 的关系

### Phase 1：3 个母版页定型
1. Dashboard
2. MessageCenter
3. StreamingWall

### Phase 2：链路工作面
4. BatchRegister
5. NurturingCenter

### Phase 3：资源支撑页统一
6. DeviceManage
7. AccountManage
8. TaskManage
9. BackupCenter
10. Statistics

### Phase 4：统一交互和动效
- sticky command bar
- 选中态
- hover / focus
- drawer / panel 过渡

---

## 9. 验收标准

只有同时满足以下条件，才算真的改好：

1. 第一眼不再像模板后台
2. 卡片数量明显下降
3. 同类页面结构高度统一
4. 高频页面操作路径缩短
5. 投屏 / 私信 / 注册 / 养号四页明显像专业工作台
6. 页面标题、文案、层级更克制
7. 即使去掉阴影，版式依然成立

---

## 10. 下一步动作

下一步不该继续全站盲改。

应该按下面顺序做：

1. 修正路由职责：确认 `/dashboard` 是否继续使用 `AccountWorkbench`
2. 只重做一个页面母版：`Dashboard / AccountWorkbench`
3. 你确认方向后，再复制到 `MessageCenter` 和 `StreamingWall`
4. 最后才扩到批量注册、批量养号和资源支撑页

