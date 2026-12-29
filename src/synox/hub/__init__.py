"""外部入口（hub，ADR 0071）：命令列與其他 AI 用 SYNOX——直接執行工具（synox call）、交辦給 SYNOX 的 AI（synox do／task）、
MCP stdio 伺服器（synox mcp）。說明在 docs/cli-and-other-ais.md，設計稿 docs/design/20261229-cli-hub.md。"""

from synox.hub.service import HubService, install, of

__all__ = ["HubService", "install", "of"]
