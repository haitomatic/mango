# Mango

Describe a robot, explore it in 3D and ask for changes in the same conversation.

![Studio opens with an interactive drawing robot and a prompt](docs/studio-start.png)

## Try Doodle

From the repository folder, run this with [uv](https://docs.astral.sh/uv/). The first run downloads dependencies. Doodle needs no account.

```sh
uv run --python 3.12 mango studio
```

Drag to turn the robot. Select **Try Doodle**, then open **Review → Play motion** to see how closely it follows a square in simulation. **Back to design** returns to your draft.

## Design your own robot

Install Mango from the same folder and check which design tools it can find.

```sh
uv tool install --python 3.12 .
mango providers
```

Sign in to Codex, Claude Code or Gemini CLI on your computer. Run **`mango studio`**. Your chosen provider receives the request and relevant project details.

Try “Make a two-wheel robot that draws a square.” Then ask “Move the pen to the center.” Select a part and choose **Change this part** to revise it. Select **Compare** beside **Conversation** to switch between the two versions.

![A deck narrowed from 78 to 70 mm in the 3D comparison](docs/studio-compare.png)

Keep the reopen command printed in the terminal. Press Ctrl+C to stop Studio. Run `mango` for the terminal workspace.

Try a [motor swap](docs/milestones/M3.2.md#change-drive-motors-in-studio) or [change the driver board](docs/milestones/M3.2.md#change-motor-drivers-in-studio) with local manufacturer CAD. Compare the fit in 3D and download the updated wiring and parts list.

## Save your design

Open **Review → Approve design**. Check what remains open, then choose **Confirm approval → Save approved ZIP**. Mango verifies the files before the download.

## Project status

Studio creates and revises digital prototypes in local browser workspaces. Use `mango studio PROJECT` for read-only review of existing projects. Physical testing and manufacturing are outside the current scope.

[User guide](docs/GUIDE.md) · [Studio controls](docs/milestones/M3.3.md) · [Development plan](docs/PLAN.md)
