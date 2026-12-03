# Admin Observability Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement and verify the tasks below.

**Goal:** 将客服指标、单轮 Trace 和真实离线评测集成到独立后台。

**Architecture:** FastAPI 在 `/api/v1/admin` 暴露只读接口，使用独立管理员令牌。前端同源代理读取 SQLite Trace 及 CLI 保存的评测快照。

**Tech Stack:** FastAPI, SQLite, React, Vite, TypeScript, shadcn/ui.

**Spec:** `docs/superpowers/specs/2026-12-03-admin-observability-design.md`

## Global Constraints

管理端默认为本机演示，客户 H5 现有行为保持。统计基于真实 Trace 和评测数据。Text2SQL 留作后续模块。

## Review Focus

无令牌和普通客户不能访问后台。空窗口及零分母返回明确的无数据。分页顺序稳定、同日边界使用北京时间。缺少完成时间的调用不可伪造耗时。离线失败仍保存报告并返回原退出码。

## Tasks

- [x] 在 `services/api/tests/test_admin.py` 编写管理权限、时间筛选、P95、分页和详情契约测试，观察接口缺失导致失败。
- [x] 实现 `services/api/app/admin/` 路由和 Trace 聚合，在 `main.py` 挂载只读路由并验证回归。
- [x] 编写评测批次读取测试，让 CLI `--save` 持久化实际结果，并验证列表与详情。
- [x] 在 `apps/admin` 复用 shadcn-admin 中导航、内容容器和表格布局，接入 `/overview`、`/traces`、`/quality` 页面，验证筛选、查看详情和空状态。
- [x] 更新 README 的本地启动与验收动作，跑 API/模拟业务测试、两个前端构建和浏览器验收。完成独立代码审查。

审查后增加北京时区午夜边界与空评测批次回归测试。浏览器验收使用本机 Vite、FastAPI 和模拟业务。Docker Compose 配置通过 YAML 检查，本机缺少 Docker CLI，未运行容器。
