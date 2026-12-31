# plugins/swarm — Swarm Orchestrator (parallel coding agents)

This plugin is the **Swarm Orchestrator**: a FastAPI sidecar (port 8210) that runs coding agents in **parallel** over isolated git worktrees, and it backs the **/swarm** UI page. It is **not** the Film Crew sequential video-production pipeline in [`/backend/services/swarm`](../../backend/services/swarm/README.md), whose `swarm` directory name is a legacy artifact and which backs the **/film-crew** UI page.

## How finished work comes in

Finished tasks go into the branch the swarm started from in dependency order, when Auto-merge is on or when you press Merge All. `integration` in `config.yaml`, in the launch dialog, or in a launch or merge request says how:

- `merge` (default): one merge commit for each task.
- `cherry-pick`: the task's own commits are replayed on top of the branch, with no merge commits. All of a task's commits go in or none do. A task with a conflict is left for review, and a task that builds on it waits.

## Failed branches

By default the branch of a failed task stays, and cleanup names it. With `remove_failed_branches` on (`config.yaml`, the launch dialog, or `"remove_failed": true` in a cleanup request), a task that failed, timed out or changed nothing leaves no worktree and no branch when the swarm ends. Its work is saved first in `.swarm-worktrees/<swarm>/.failed-work/`:

- `<task>.patch`: everything the agent left, committed or not. It is checked to give back the same files before the branch is removed. `git apply` restores it.
- `<task>.log`: the agent's log.
- `<task>.json`: the starting commit, the commit messages, and the files your `.gitignore` covers, which are not in the patch.

Work that cannot be saved exactly keeps its branch. Branches waiting for review and branches of a cancelled swarm are never removed this way. Cleanup keeps the saved work; a cleanup request with `"discard_unmerged": true` deletes it.
