<p align="center"><img src="assets/memguard_logo.png" alt="memguard — Resource management for autonomous AI agents" width="720"></p>

**The resource manager for autonomous AI agents on macOS.**

Running several AI agents on one Mac can bring it down. Each agent starts its own jobs: model inference, structure prediction, data processing. Together they can use up all the memory, and the Mac freezes or restarts. memguard stops that from happening.

It watches every job on your Mac, **including GPU memory that Activity Monitor doesn't show**. When memory runs low, it **tells the agent responsible** so the agent can shrink its job. If that doesn't help, memguard pauses the largest job and resumes it once memory frees up. A job is killed only as a last resort.

**Nothing to configure. No changes to your agents.** Install it once and it runs in the background.

## Install

1. Download the latest **memguard .dmg** from [Releases](https://github.com/memguard-agent/memguard/releases).
2. Open it and double-click **Install memguard**.
3. Answer the questions. That's it.

Requires macOS. Tested on macOS 26.5.

## What you'll notice

- **Normally, nothing.** memguard uses almost no resources.
- **A shield in the menu bar** shows that memguard is active. Click it for the [menu](#menu-bar) described below.
- **When memory gets low,** you get a notification naming the job that uses the most memory.
- **Your Claude Code agents are told too.** An agent learns that its job is using too much memory and how to reduce it, before anything gets paused. It is also told if its job is paused, resumed or stopped.
- **If your disk is almost full,** you get a notification: macOS needs free disk space when memory runs low, and without it the Mac can freeze. While swap space is short and macOS reports memory pressure, memguard acts earlier, as if less memory were free.
- **If memguard itself stops running,** you're asked what to do: restart it, see why it stopped, or be reminded later. Your Claude Code agents tell you too.
- **If memory stays critical,** the largest job is paused and continues on its own once memory frees up. Your agents themselves are never stopped, only the jobs they started. Apps such as Terminal, Finder or your browser are never paused or stopped.

| Free memory | What memguard does |
|---|---|
| under 6 GB | notifies you |
| under 3.5 GB | warns the agent, then pauses its job about 30 seconds later, or at once if memory is falling fast |
| under 2 GB | pauses the largest job immediately; if memory is still critical 10 seconds later, or keeps falling, stops it |
| back above 6 GB | resumes the paused job |

## Menu bar

<p align="center"><img src="assets/memguard_menu.png" alt="The memguard menu: on/off switch, room for new jobs, free-memory chart, recent activity, log" width="320"></p>

Click the shield to open the menu. From top to bottom it shows:

- **Status and switch.** Whether memguard is active, and a switch to turn it off and on. The shield itself changes with the status: a check mark normally, an exclamation mark while memory is low, a slash while memguard is off.
- **Room for new jobs.** The memory a new job can use before memguard would step in: the free memory less the 3.5 GB that memguard keeps free.
- **Free memory over the last 60 minutes.** The red line marks the 3.5 GB below which jobs are paused.
- **Recent activity.** The jobs memguard recently paused, resumed or stopped.
- **Open log.** The full record of what memguard did, newest entry first.

When a newer memguard is released, the menu also offers the download.

## Protect important programs

To make sure a program is never paused, add part of its name to the file `~/.config/memguard/exempt`, one name per line. For example:

```
redis-server
my_server.py
```

To leave a whole folder alone, add it with `dir:` in front. memguard then never pauses anything running in that folder, or anything started by an agent working in it:

```
dir: ~/code/important_project
```

## Uninstall

Open the disk image again and double-click **Uninstall memguard**.

## License

memguard is licensed under the [Apache License 2.0](LICENSE).
