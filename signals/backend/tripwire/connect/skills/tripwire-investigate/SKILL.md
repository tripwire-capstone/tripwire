---
name: tripwire-investigate
description: Looks into the problems Tripwire's signals found in an AI agent's conversations (clusters of similar failures), finds their likely cause in the code and proposes fixes. Use when the user asks what's going wrong with their agent, mentions Tripwire signals, clusters or alerts, or wants to fix what Tripwire flagged.
---

# Investigate what Tripwire found

Tripwire runs "signals" (an LLM judge looking for one kind of problem) over the agent's conversations
and groups similar findings into clusters. Its MCP server, registered as `tripwire` by the install
script, has three tools:

- `list_projects`: the projects the user can see, each with its name, workspace and id.
- `list_problem_clusters` (days, limit, project): the clusters with the most warning or critical
  events, biggest first.
- `get_cluster` (cluster_id, examples, project): what goes wrong in one cluster, the likely cause of
  each event, and example events with links to their traces in Laminar.

**Pick one project and keep it for the whole investigation.** Pass its id as `project` on every
call: clusters and events don't cross projects. Which one, in this order:

1. The project the user named ("the support bot"): find it with `list_projects` by name.
2. Otherwise, the folder's `.env` `TRIPWIRE_PROJECT` (grep for the name; don't print the file).
3. Otherwise, call `list_projects`: a single project is the one; with several, show them and ask
   which. Never guess.

If the user named a project that `list_projects` doesn't show, say so: it isn't one of their
workspaces' projects. If the tools aren't there, the MCP server isn't registered or isn't logged in:
tell the user to run Tripwire's install script again, or to log in when their coding agent asks.

## Steps

1. **Find the biggest problems.** Call `list_problem_clusters` (7 days unless the user said
   otherwise). Show the top few in one line each: name, how many events, critical or warning.
   If the user named a problem, find its cluster instead.

2. **Understand one cluster.** Call `get_cluster` for the cluster to look at (the biggest, or the one
   the user picked). Read the summaries and causes: what does the agent do wrong, and when?

3. **Find it in the code.** Search this repository for where that behavior comes from: the system
   prompt, a tool definition or its description, the code that builds the context, a retry or
   fallback path. Quote the lines you think are responsible.

4. **Propose a fix,** smallest first: a prompt change, a tool description, a guard in code. Say which
   events it would have prevented and what it might break. Don't change code until the user agrees.

5. **After a fix ships,** the cluster should stop growing: suggest checking it again with
   `get_cluster` in a day or two.
