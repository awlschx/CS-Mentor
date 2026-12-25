---
title: MySQL InnoDB 事务隔离级别、MVCC 与 Next-Key Lock 深度解析
subject: database
knowledge_node_code: database.tx.mvcc_locks
---

# MySQL InnoDB 事务隔离级别、MVCC 与 Next-Key Lock 深度解析

## 四大事务隔离级别与并发异常

SQL 标准定义了四种隔离级别，用于解决脏读（Dirty Read）、不可重复读（Non-repeatable Read）和幻读（Phantom Read）：

1. **读未提交（Read Uncommitted, RU）**：可能发生脏读、不可重复读、幻读。
2. **读已提交（Read Committed, RC）**：解决脏读，但仍存在不可重复读与幻读。
3. **可重复读（Repeatable Read, RR，InnoDB 默认级别）**：解决脏读与不可重复读，并通过 **MVCC + Next-Key Lock** 在很大程度上解决幻读。
4. **串行化（Serializable）**：强制读写加锁串行执行，完全避免三类异常但并发吞吐最低。

## MVCC 多版本并发控制底层三剑客

InnoDB 的 MVCC 依赖三个核心组件实现无锁非阻塞的 **快照读（Snapshot Read，即普通 `SELECT`）**：

### 1. 隐藏列与 Undo Log 版本链
每行聚簇索引记录包含两个关键隐藏列：
- `DB_TRX_ID`：最近一次修改该行记录的事务 ID。
- `DB_Roll_PTR`：回滚指针，指向 `undo log` 中该行的上一个历史版本，所有历史版本串联成单向版本链。

### 2. ReadView 一致性读视图
ReadView 包含四个核心字段：
- `m_ids`：生成 ReadView 瞬间系统中活跃（未提交）的读写事务 ID 列表。
- `min_trx_id`：`m_ids` 中的最小值（低水位）。
- `max_trx_id`：生成 ReadView 时系统应该分配给下一个事务的 ID（高水位）。
- `creator_trx_id`：创建该 ReadView 的当前事务 ID。

**可见性判断规则**：沿着版本链依次取出记录的 `trx_id`：
- 若 `trx_id == creator_trx_id` 或 `trx_id < min_trx_id`：说明是自己修改或早在视图创建前已提交，**可见**；
- 若 `trx_id >= max_trx_id`：说明在视图创建之后才开启的事务，**不可见**；
- 若 `min_trx_id <= trx_id < max_trx_id`：若 `trx_id` 在 `m_ids` 活跃列表中则未提交**不可见**（顺着 `DB_Roll_PTR` 找上一版本），否则已提交**可见**。

### 3. RC 与 RR 的本质区别
- **RC（读已提交）**：**每一次执行普通 `SELECT` 时都重新生成一个新的 ReadView**，因此能读到其他事务刚提交的修改。
- **RR（可重复读）**：**仅在事务第一次执行普通 `SELECT` 时生成一次 ReadView**，后续整个事务期间复用该 ReadView。

## InnoDB 在 RR 级别下真的完全解决幻读了吗

面试高频追问点：**RR 级别分两种读模式处理幻读，且存在特殊边界情况**：

- **快照读（普通 `SELECT`）**：依靠复用首次生成的 **ReadView** 防止看到新插入的行。
- **当前读（`SELECT ... FOR UPDATE`、`UPDATE`、`DELETE`）**：依靠 **Next-Key Lock（临键锁 = Record Lock 记录锁 + Gap Lock 间隙锁）** 锁住索引记录及区间缝隙，阻止其他事务在区间内插入新记录。
- **幻读仍会发生的特殊场景**：事务 A 先执行快照读（未查到 `id=5`），事务 B 插入 `id=5` 并提交；随后事务 A 执行 `UPDATE t SET name='x' WHERE id=5`（当前读修改了新行，将该行的 `DB_TRX_ID` 改成了事务 A 自己的 ID），此时事务 A 再执行快照读就能看见 `id=5`，产生幻读！解决方案是在事务一开始就使用 `SELECT ... FOR UPDATE` 加临键锁。
