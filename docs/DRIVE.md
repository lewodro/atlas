# The united drive

Every Atlas instance shares one drive at `data/shared` (override with
`ATLAS_SHARED_DRIVE`). It is separate from each agent's workspace: the
workspace is private and confined, the drive is common ground.

```bash
atlas tools run share --args '{"action":"list","path":"."}'
atlas tools run share --args '{"action":"write","path":"notes.md","content":"..."}'
atlas tools run share --args '{"action":"read","path":"notes.md"}'
```

Agents use `share` to list, read, write and create folders, and append notes to
`HANDOFF.md` when passing work to another instance. A `fleet tournament` writes
`WINNER.md` there with the winning label and scores. The web UI shows the drive
in Settings → Harness and a live change bar at the bottom of the window.

Put `ATLAS_SHARED_DRIVE` on a persistent disk or a mounted NFS/SMB share when
running several instances on a server. Back it up with `data/atlas.db`.
