# Mango

Describe a robot, explore it in 3D and ask for changes in the same conversation.

![A two-wheel drawing cart and the prompt for changing it in Studio](docs/studio-design.png)

## Design a robot

Install from this checkout with [uv](https://docs.astral.sh/uv/). Sign in to Codex, Claude Code or Gemini CLI on your computer.

```sh
uv tool install --python 3.12 .
mango studio
```

Try “Make a two-wheel robot that draws a square.” Then ask “Move the pen to the center and make the body narrower.” Studio keeps the previous model visible while it works. Select a part in 3D and choose **Change this part** to focus a request. Open **Conversation** to compare the result with the previous version.

Save the reopen command printed in the terminal. Press Ctrl+C to stop Studio. Run `mango` for the terminal workspace.

## Try Doodle

Run `mango studio --doodle-jobs` for an offline example. Open the printed link, turn the robot and select **Try Doodle**. No account needed.

![Doodle in the interactive preview](docs/doodle-welcome.png)

## Project status

Studio creates and revises digital prototypes in local browser workspaces. Use `mango studio PROJECT` for read-only review of existing projects. Approval stays in the terminal. Physical testing and manufacturing are outside the current scope.

[User guide](docs/GUIDE.md) · [Studio controls](docs/milestones/M3.3.md) · [Development plan](docs/PLAN.md)
