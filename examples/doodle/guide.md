# Doodle · a pen on two wheels

Doodle draws a straight line by moving both wheels together. To turn a corner, it rolls them in opposite directions. The pen sits exactly between the wheel centers so it stays over the corner while the deck pivots around it.

The nominal robot measures **100 × 84 × 92 mm**. The controller end is the front (+Y), the battery end is the back and the paper is at Z = 0. Only the orange deck is intended for printing. The other solids reserve space for purchased parts. The deck measures 78 × 84 × 17.5 mm in its print orientation. Check the available space on your printer before slicing.

## Try the motion first

Every build replays the eight commands in `plan.json` and compares the pen's path with the requested square. Open `trajectory.svg` in the run folder to see it. The build fails if the pen strays more than 1 mm from the path, misses a corner or ends away from the start in the ideal model. Run `python3 extras/square.py` from this folder to see how the counts follow from the wheel size and track. It exits with an error if `plan.json` sends different counts.

With 40 mm wheels and 360 counts per wheel revolution, one count moves the tread about 0.349 mm. A 50 mm stroke takes 143 counts per wheel. For each left turn the treads travel opposite quarter circles of radius 46 mm, or 207 counts apiece. Repeat the stroke and turn four times. The replay closes the square with a worst corner error of 0.12 mm. The model assumes equal wheels, perfect traction, a centered tip and exact stops. Motor dynamics, slip and pen drag still need a bench test.

## Check the fit before buying or printing

- Measure the **entire** geared motor including encoder. Each body has 26 × 12 × 10 mm of space, with a 3 mm diameter shaft projecting 10 mm. The wheel overlaps 7 mm of shaft. Select matching retained hubs and verify the shaft center height. Adjust the design if the encoder or leads need more room.
- Allow 48 × 24 × 12 mm for the battery pack and 40 × 22 × 8 mm for the controller, including attachment pads. Check switch, cable and connector access. The model omits cables, pads, ties and shims.
- Print a short test collar first. The 10.5 mm bore leaves 0.25 mm per side on a 10 mm barrel. Tune the bore for the printer and test a thin removable shim. The full collar has a 3.25 mm radial wall. Print the deck flat, collar up, and check that all eight 3.5 × 2.5 mm strap slots are open.
- Have four 2.5 mm wide cable ties, removable mounting pads, a glide attachment and a thin barrel shim on hand in addition to the modeled parts.

`components.json` lists every part Doodle needs, including the ties, pads, adhesive, shim, wire and tools the model omits. Its sizes are the space the model reserves and its ratings are unknown, so each purchased part is only a proposal. When you choose one, record its part number, revision and datasheet or measured values, then mark it verified with your name and the date. The build fails if a chosen part is larger than its space, a wheel differs from the plan's 40 mm or an encoder differs from its 360 counts per revolution.

## Assemble and check balance

1. Strap the motors under the deck with shafts facing out. Center each body between its slots. Set the wheels 92 mm apart at the tread centers and check both spin freely. Each inner face should clear the deck by 3 mm.
2. Fit the trailing glide under the battery, 31 mm behind the axle. Include any adhesive in its 25 mm installed height. All three supports should touch the paper.
3. Mount the battery behind the collar and the controller in front. Check the robot rests on the glide without rocking. The combined center of mass must project inside the triangle formed by the two tread contacts and the glide. Shift the pack rearward if the front tips down.
4. Slide the marker in until it just leaves a dot. Shim it gently. If either wheel lifts, reduce tip pressure.

## Connect and calibrate

Choose a controller with two independently reversible motor channels and two encoder inputs. Check the pack voltage range against the board and motors, the driver ratings against each motor's stall current, and encoder levels against the inputs. Use the selected parts' pinouts. With power disconnected, route the switched pack to the supply input, each motor to its own channel, and the corresponding encoder signals and returns to the controller. Keep leads clear of the wheels.

Verify encoder direction with the wheels raised. Positive counts on either side mean rolling forward. For a hardware implementation, run each segment toward its two count targets, slow near the ends and stop both channels on a timeout or a stalled encoder. Start with the marker removed. Measure travel over several turns to calibrate rolling diameter and use a full pivot to tune effective track. Then draw on scrap paper, measure all four sides and record the closing gap. A loop at each corner suggests the tip is off the axle midpoint.
