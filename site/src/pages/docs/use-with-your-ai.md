---
layout: ../../layouts/Doc.astro
title: Use with your AI
description: Connect Warp, Claude Code, Claude Desktop, Codex, Cursor or another AI app to your CanonGraph project.
---

# Use with your AI

Your AI app does the talking. CanonGraph gives it one place to search, with a source for what it finds.

## Connect

1. Open **Settings, then AI**.
2. Click **Connect** next to your AI app.
3. Start a new session in that app. For Claude Desktop, quit it and open it again.

4. Start a new chat and ask: *"Use the canongraph tools to tell me what this project is about."* Name CanonGraph in that first question. If you only ask whether it is connected, the app may check its online connectors and miss CanonGraph, which runs on your Mac.

If Claude Desktop still can't see it, click **+** next to the message box, open **Connectors** and check that **canongraph** is on.

CanonGraph backs up the app's settings first and keeps any other tools you had set up.

The AI app then follows the project you have open in CanonGraph.

## Warp and other terminals

Claude Code and Codex run in any terminal, so once one of them is connected there is nothing more to set up in Warp, Terminal or iTerm:

1. Open a new tab.
2. Run `claude` or `codex`.
3. Ask: *"What do you know about this project?"*

With Claude Code, each new session starts with what is new in the project. Type `/canongraph` to see the skills CanonGraph adds, such as recalling facts, filling a template and importing a call.

**Warp's own agent** can connect too. In Warp, open its settings for agents, find **MCP servers**, add a server and paste this, with your own user name:

```json
{
  "mcpServers": {
    "canongraph": {
      "command": "/Users/YOU/Library/Application Support/CanonGraph/bin/canongraph-mcp",
      "args": ["serve"]
    }
  }
}
```

The same snippet works in other apps that can start a local MCP server.

## Work with it

| When | Ask something like |
|---|---|
| Starting the day | "What changed in this project since Monday?" |
| Checking a point | "What does the lease say about early termination? Quote it with the page." |
| Working with numbers | "Add up 2025 spend by vendor and show the ten largest." |
| After a call | "What did we agree on the last call, and does the contract say the same?" |
| Making something | "Fill my board-update deck from this project and cite every figure." |
| Keeping something | "Remember that we agreed to use the audited 2025 figures." |
| Wanting it every time | "Make a panel with every contract that ends this year." |

## Ask for sources

Your AI app can quote a document with its page, cell or minute. If you want that every time, say so: *"Cite the document and page for every figure."* Open the source before you rely on a number.

## Save what you decide

Say *"Remember that we agreed to use the audited 2024 figures."* The note is there in later sessions, in any connected AI app.

## Use it with your other tools

CanonGraph works next to connectors such as Gmail, Google Drive and Slack. For example: *"Read the latest thread with the supplier and save what we agreed to my project."* Your AI app moves the information, using the access you gave it.

## Link projects

Link two projects when one should be able to draw on the other. Projects you don't link stay separate.

## What can't connect

CanonGraph runs on your Mac, so your AI app has to run there too. An AI app that works only in a web browser can't reach it. You can still click **Context pack** on an answer in CanonGraph, then copy a short brief with its sources.

Want to connect something else? See the [developer guide](../../developers/#connect-an-mcp-client).
