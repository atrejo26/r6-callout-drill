# 3D map models

Work in progress. The web app shows it in a "3D maps (beta)" tab, off by default; the website serves the
generated `3d/` folder at the root of the repository (the `--app` command below, from the `--hd` models, with
callouts.json's map ids). `build_model.py` turns R6Calls' floor art into a 3D model,
`viewer.html` shows it, and `props/<map id>.json` holds everything placed or corrected by hand.
`props/bank.json` is the finished reference: read it before starting another map. What is estimated or unsure on each map is listed in `OPEN-POINTS.md`.

    python3 tools/map3d/build_model.py <work> <map id>              # model.json + textures
    python3 -I tools/map3d/make_demo.py <work>/model/<map> out.html # one self-contained page
    python3 -I tools/map3d/make_demo.py --site out/ bank=<work>/model/bank ...  # all maps with a picker
    python3 tools/map3d/build_model.py <work> <map id> --hd         # sharper pictures, in <work>/model-hd
    python3 -I tools/map3d/make_demo.py --app <three-dir> 3d/ bank=<work>/model-hd/bank ...  # the website's 3d/
    python3 tools/map3d/tiles.py <work> <map id> <floor> out.png [x y w h] [--plain]   # photo + overlay
    node tools/map3d/views.js page.html prefix "name:Floor:px,py,h:tx,ty,h" ...        # screenshots
    python3 tools/map3d/openings.py <work> <map id> <floor> out.png  # every door and window beside the art
    node tools/map3d/walk.js page.html [open] [out.json]             # walks in from the spawns: rooms that cannot be reached
    python3 tools/map3d/crossed.py <work>/model/<map> ...            # outlines that cross themselves: must be 0
    python3 tools/map3d/blocked.py <work>/model/<map> ...            # rails or walls across the ends of stairs
    python3 tools/map3d/reach.py <work>/model/<map> ...              # things in doorways, rooms nobody can walk into
    python3 tools/map3d/edit.py <map id> < edits                     # change props/<map id>.json and keep its layout

`marks.js` reads the drawing's symbols (cameras, extinguishers, gas pipes, bomb sites, spawns, room names);
`build_model.py` runs it by itself. Drone tunnels come from the drawing's purple strips (`drone_holes`).

Map ids: bank border chalet club villa labs fortress kafe lair. Floor numbers: 0 Basement, 1, 2, 3; the
level above the last playable floor is the roof.

## Coordinates

Layer pixels: x right, y down, the numbers on `tiles.py`'s grid. Everything placed on a floor uses that
floor's own picture. On Bank, Villa, Border and Fortress all pictures share one frame, so a stairwell has
the same x, y on each floor. Kafe, Clubhouse, Chalet, Nighthaven Labs and Lair are drawn as seen from one
camera, so higher floors are larger; `fit` brings each floor into 1F's frame. To carry a point from one
floor's picture to another's: `x1F = x * scale + dx`, then undo the other floor's fit.

On floors painted in perspective (`lean`, below) the art also shows the faces of the walls that look towards the
camera. `skins.py` cuts them out, stretches them to size and packs them into `walls<floor>.webp`; walls that face
away take the colours of the walls seen in the same room. Outer walls of 2.8 m and more whose face is seen wide enough
wear their picture too; the others keep the map's facade. On the other maps the inner walls are plain. Plain walls,
on every map, are tinted by the light and colour of the painted floor in front of them (`glow` in `skins.py`).
Breakable walls have both looks: yellow panels, and with the button "Soft walls" (U) off the same pictures as their neighbours, as in the game.
"Barricades" (X), off by default, boards up every outer door and window as at the start of a round; archways (`arch`), openings lower than a door (`low`) and those wider than 3.1 m stay open.

The floor under and right beside the walls is painted over with the floor next to it (`flatten` in `lean.py`), as the
walls' white lines in the art reach a little past the walls.

The top of a table or chair wears its picture, and the same picture lies on the floor between its legs. `under.py`
paints small patches of clean, shaded floor for that (`clean<floor>.webp`); the viewer lays them under everything
on legs. Dark floors and wall faces are lifted a little when their middle tone is nearly black (`brighter` in
`build_model.py`, the exponent in `skins.py`), so that a night map still shows its rooms.

## props/<map id>.json

    { "metres_per_px": 0.0200,
      "floors": { "1": { ... }, "2": { ... } } }

`metres_per_px`: metres of the model per pixel of 1F's drawing. All nine come from recorded matches: the places of players
and bullet marks were laid over the drawn walls (one scale and one origin per map). **One metre here is 1.2 metres of the game**,
on every map, so that furniture has everyday sizes. In these metres the game uses the same sizes everywhere: door 1.83 high and 1.0 or
2.0 wide, window from 0.76 to 1.99 and 0.82 or 1.61 wide, inner wall 0.17 (some 0.34), outer wall 0.34, table, desk, counter and
cabinet 0.75, bed 0.65, pool table 0.64. The drawings paint walls 2-4 times too thick and openings too wide, see "props/exact". `drawn_per_px` keeps
the older scale of the drawn sizes of cars, trees and the like. For a new map without recordings take things of known size: a double door 2.0, a car 4.3-4.6.

`heights`: `{"0": z, "1": 0, "2": z, "3": z}`, each floor's height, from the heights at which players stand (game height / 1.2). They replace `storey`.

`storey` (default 3.4): floor to floor in metres, at the same furniture-sized scale. Bank, Clubhouse, Kafe,
Labs and Villa come from player heights in real replays (r6-stats-app's `viewer/maps/calibration.json`:
its metres are about 1.35 times ours, so its storeys of 3.9-4.8 are 2.9-3.6 here). `thin_walls: false`
drops partition walls thinner than 7 px. `faces: false` goes back to an outer stone layer instead of working
out which side of each wall is outdoors. `label_match` (0.7): how well a floor's
own room names must line up before they are trusted over the best floor's. `style`: `{"facade": "stone|brick|plaster|wood|concrete|panel",
"facade_color": "#rrggbb", "wall_color": "#rrggbb"}`, the outside walls and the usual inside wall colour, and if wanted
`band_color` (the ledge at each storey) and `rail_color` (railings of wooden balusters in this colour, not glass and steel), `cap_color` (the coping along the roof's edge), `bank` (bare rock in this colour where walls hold back raised ground, Lair). `light`:
`{"sky": "#rrggbb", "horizon": "#rrggbb", "ambient": [above, below, strength], "sun": [colour, strength, compass degrees,
height degrees]}`, the time of day in the map's own art; without it, plain daylight.
The sun belongs where the picture's own shadows say, or everything has two of them: try suns and take the one whose shadows fall on the dark places.

Per floor, all optional:

| key | value |
|---|---|
| `items` | `[type, cx, cy, width, depth, degrees clockwise, height m, "#rrggbb", lift m]`; all after depth optional (`null` skips one). A colour replaces the floor photo's; lift raises it off the floor |
| `paths` | `["counter" or "lowwall", thickness, [[x,y],...], height m, "#rrggbb"]` along a line (counter curves are smoothed); `["pergola", slat spacing, outline]`, with `90, "#rrggbb"` behind it dense slats of that colour running west to east (with a lift as a last number: boards that nearly touch, held by the walls, that much over 2.5 m); `["garland", width, [[x,y,height],...], null, "#rrggbb"]` fir twigs with small lights, hung from point to point; `["flag", 1, [[x,y,height],...], null, "#rrggbb"]` one stripe of a flag between two points on its pole and two at the loose end (over sloping ground a leaning pole and its flag take the height of the pole's foot); `["girder", width, [[x,y,height],...], thickness, "#rrggbb"]` runs freely through points in space: beams, poles, arches, a crane's arm (thickness 0: a round pipe or hose, bent smoothly at its points); `["wire", diameter, points, height, "#rrggbb", lift, bracket]` is a coil of barbed wire, held by brackets when a length for them is given; `["platform", 0, outline, height]` is a solid of any shape with the picture on top; `["earth", 0, outline, height, "#rrggbb"]` is solid ground around a dug passage, rock on all sides, given where it truly stands; `["bars", thickness, points, height, "#rrggbb"]` is a row of upright bars. `["board", 5, [[x0,y0],[x1,y1]], 1.5, "#rrggbb", 1.0]` closes a window: give it on the wall as drawn, it stays exactly in that wall. A sixth entry on any path lifts it off the floor |
| `stairs` | see below |
| `voids` | `[x0,y0,x1,y1]` cut out of this floor: stairwells, small atria |
| `void_polys` | the same as outlines. Also turns off the automatic opening search (2F and up), so list every opening |
| `slab_polys` | the whole floor outline by hand, for ragged roofs. Also turns off the automatic search |
| `norail` | `[x0,y0,x1,y1]` where the railing round an opening, or the roof's parapet, must have a gap (stairs arriving or leaving) |
| `hatches` | `[x,y]` hatch centres by hand, all of them, where a wall hides part of a symbol |
| `not_wall` | `[x,y]` on a white object wrongly read as wall |
| `levels` | `[{"pts": outline, "z": -0.7, "side": "#rrggbb", "items": true}, ...]`: parts of the floor that lie lower (or higher) than the rest: water basins, a pit, a sunken room. The walls round a lower part go down to it (`wall`: `"#rrggbb"` colours their feet inside). With `items` whatever stands there moves along; without, give things there their own lift (Lair's boats). `slope`: `[[x, y, height], [x, y, height]]` makes it a ramp between two points, `z` its lower end |
| `split` | `[{"pts": outline, "z": -0.85, "reach": 0.5}, ...]`: rooms of this floor that lie lower than the rest (Clubhouse's 1F) or higher (`z` above 0); `less`: metres its ceiling hangs lower than the floor above. Each part is built as a floor of its own, with its own perspective, wall height, picture and doors, and joined to this one. Draw the outline along the middle of the walls, by their feet, and along the foot of open edges. Walls within `reach` metres of a part's room stand on its floor, a door on the higher of its two sides. Everything standing in the outline moves along; the steps up (`flight`, `to` = rise / (storey - z)) belong to the lower part, and so does the wall below their top |
| `erase` | `[x0,y0,x1,y1]` clears walls, doors, breakables and windows |
| `pillars` | `[x,y,r]` round pillar the build missed |
| `add` | `{"walls": [[x0,y0,x1,y1,thickness],...], "soft": ..., "windows": ..., "doors": ...}` straight pieces, any angle; replaces what is there. Use it for doors and windows in diagonal walls, and to fix a door read as a window or the reverse. Applied in the order walls, soft, windows, doors, each over the last: put a `walls` piece over a wrong opening, then the right one |
| `fit` | `[scale, dx, dy]`: this floor's x * scale + dx, y * scale + dy is its place in 1F's picture. Never on 1F itself |
| `lean` | `[c, x, y]` on floors painted in perspective (Clubhouse, Kafe, Chalet, Labs, Lair): the camera hangs over (x, y) of the floor's picture, and c is the height of the wall tops over the camera's. What is tall leans away from that point in the art: the white wall lines lie where the TOPS of the walls are seen and the strip beside each is its face. Everything in this file is still given where it is DRAWN, with its true height; the build moves walls, items and stairs to where they stand and straightens the floor picture (`lean.py`). `fit` is the fit between the drawn walls. `street` is not moved, except what is drawn against the building |
| `upright` | `[[x0,y0,x1,y1], ...]` parts of such a floor that are drawn straight from above and stay where they are. A fifth value `[sx, sy, dx, dy]` gives the part a place of its own in 1F's picture: x * sx + dx, y * sy + dy (Labs' Basement tunnel, drawn at 1F's scale and not at the Basement's) |
| `headers` | `[x0,y0,x1,y1]` beams over open archways: on some maps (Villa, Fortress) the art fills such a gap between two wall ends with an even grey or brown strip. The build puts a beam 2.2 m up and wipes its picture off the floor; it wears the plaster and light of the walls beside it. A gap without a strip has none | Seen from above they are dark, as drawn, and so are plain archways (`arch`).
| `arch` | `[[x, y], ...]` openings from `add.doors` that are plain archways (the drawing shows no door sign there): no frame, never boarded up |
| `fixed` | `[[x, y], ...]` windows the drawing shows as solid wall: nobody gets through, so they are never boarded up |
| `sash` | `[[x, y, lower, upper edge in metres], ...]` windows that don't run from 0.76 to 1.99 m, x, y as drawn. On floors seen at an angle the painted wall face shows it (Kafe's White stairs: one tall window past the floor, as a part on 2F and one on 3F) |
| `low` | `[x,y,height]` openings lower than a door, at the doorway nearest to the point: the see-through fireplace on Kafe's 2F. No door frame, and the wall goes on above |
| `drones` | `[x,y,degrees it faces]` mouth of a drone tunnel by hand, on the face of a wall that is only a path, or where the symbol is not found |
| `hang` | `[kind,x,y,deg]` a camera (`cam`), extinguisher (`fe`) or gas pipe (`gp`) where the picture itself shows it: its foot on the wall and the way it faces. Takes the place of the drawing's mark within 2 m, which only stands near it |
| `no_drone` | `[x,y]` of a drone tunnel mouth to leave out: where a duct climbs to another floor instead of coming out |
| `skip` | `true` leaves a level out |
| `raise` | `[height m, outline]`: part of a roof that lies higher. Items on it need the same lift (Bank) |
| `cloths` | hanging awnings: `pts`, the outline from the north-west corner clockwise with a point half way along each side; `h`, the heights of the four corners; `sag`; `ropes` `[corner 0-3, x, y, height]`; `store` `[x, y, scale]`, an empty part of the picture where the cloth's own picture is kept; `fill`, a box of whole floor tiles to lay under it. `from` instead of `store` and `fill`: the outline the picture is taken from, for a roof drawn beside its place (Fortress, Nighthaven Labs) |
| `deck` | `[x0,y0,x1,y1]` a clean piece of floor holding whole tiles. It is laid under every beam, plate and palm crown that hangs over the floor (they need a colour of their own), in place of their picture. Without it those places are filled from the floor beside them (Labs' roof) |
| `paint` | `{"pts" or "circles": [[x,y,r]], "fill": box, "grow": px}` covers something in the picture with ground: the top of a tall tank, drawn beside its foot (Clubhouse); `{"pts", "color": [r,g,b]}` gives a plain floor where the art shows nothing (Chalet's west porch) |
| `mend` | the same form as `paint`, but laid over the FINISHED floor picture, after the correction for `lean`: for torn edges and scraps that the correction leaves (`"grow": 0` keeps to the outline). `"heal": true` lays only the grain of the clean `fill` box over the hole, mirrored so that no tiles show, and takes the light from the good floor around it (`"near"`: how far that floor may differ from the box, default 45); `"over": true` draws a `color` line on top of what was filled before; `"shade": [x0,y0,f0,x1,y1,f1], "soft": 4` darkens the outline from factor f0 at one point to f1 at the other (the shadow under Bank's curved stair) |

Beside the floor numbers, `floors.street` takes `items` and `paths` for what stands around the building
(vehicles, trees, walls), on 1F's pixels, coloured from the street picture. Coordinates may be negative. What is taller than about 2.6 m, other than
trees and vehicles, shows with a single floor only where it cannot cover it: neighbouring houses with all that stands on their roofs
(they fade out while they stand between the camera and any part of the floor in the picture), and things further off than 1.5 times their height. The rest shows only in Whole map.
Vehicles without a colour of their own take a cut-out of the painting with them, in the sheet of crowns, and the ground
under them is filled in from around them; the glow painted round a police car's red and blue lights is taken off its cut-out (`unlit`), as the light bar is built. Trucks come in five shapes: truck (flat nose, roof hatch, a box), lorry (the same
with an open bed behind the cab), ambulance (a car's nose, a box), stepvan (the box begins at the windscreen) and snub (the
same with a bonnet); the cab gets the colour painted at its place, the box its own.
Trees and rocks wear the picture seen from above unless given a colour.

`street.tops: true` (with `street.camera`) is for a street whose raised things (boxes, low walls, canopies, sheds) are all written at their true FEET, as they should be:
their tops then wear the picture where that camera saw them, they take their tone from there, and what is painted of them beside their foot is taken off the ground.
A thing painted at (x, y) with its top at height h stands at camera + ((x, y) - camera) * (1 - h / camera's height), and is that much smaller. Palms and trees: their foot, the painted
crown as tenth value. To check which of the two a piece was written at, slide its outline along the line to the camera and compare it with the painting's edges.
`hills.over` (metres) widens the outline of a raised deck, as the camera saw it, so that its painted parapets do not lie on the land or water beside it; `hills.seen` are outlines of the
land or water that the camera saw through openings in the deck. A `house` that runs past the sheet's edge gets no picture: split it there. `helicopter` narrower than 1 m across: without rotor.
Land lower than the 1F level reaches past the sheet's edge as far as it was seen (`reach()` in the viewer).
`street.camera` `[x, y, height m]` is for maps whose surroundings are drawn in perspective: the place the street picture was taken
from. A `house` in `items` stands on its true foot and wears roof AND fronts as that camera saw them. Its foot is
camera + (drawn roof edge - camera) * (1 - its height / the camera's). The seam lines of the drawn fronts all point at (x, y): measure a few
and take the point nearest to all. A house painted from elsewhere takes its own `[x, y, height]` as a last entry, after the lift (Kafe).
With a fourth figure, `[x, y, height, 1]`, it keeps a picture of its own in `crowns.webp`, and foot, walls and roof as painted go off the
ground: for tall things that lean far over land that is seen (Fortress' towers). A tower's height is camera * (1 - 1 / ratio), ratio = drawn
roof edge / foot, both measured from the camera's point.
A fourth figure of 2 keeps the picture but leaves the ground alone: for a hoarding or the like that stands on another house's roof and is taken
off that roof with `street.behind` `[[outline as painted, [dx, dy]], ...]`, which works like `street.clone` but only after house fronts and own pictures
are cut out (Bank's billboard). Its foot and top both follow from the painted poster: the lower edge / the upper edge, from the camera's point,
= (1 - top / camera's height) / (1 - foot / camera's height).
Without a colour its hidden sides borrow the picture of a side that is seen well (`houses.py`); with one they are plain in it (a mural must
not show twice). A lifted `house` (or `hip` with the camera as its last entry) on another's roof is a cornice, a ventilator or a hoarding. The camera's
height comes from storeys: 3 to 4 m each. In the round view the houses that stand between the camera and what it looks at fade away (not towers slimmer than 5.8 m).
The fronts that houses wear are laid flat from the full-size painting and kept in `fronts.webp`, so they stay sharp however coarse the ground's
picture is; what another house hides is filled in from matching storeys of the same front. A front painted at so flat an angle that its storeys run into
each other can have its windows set in clean: `street.panes` `[x, y, side ("n" "e" "s" "w"), columns, rows]`, where x, y is the house nearest and columns
(from the left) and rows (from the top) are `[from, to]` in hundredths of the front. Only for windows that can be made out in the painting.
Two more entries set a whole front in clean where it's too smeared to be used at all: the wall's colours `[[hundredths from the top, "#colour"], ...]`
and what is on it, `[[from, to, upper, lower edge, "#colour"], ...]` in hundredths too (bands, piers, panels, panes). Measure both in the painting; what
stands out from the wall (fire escape, air conditioners, dishes) is built as items instead. A hidden side that borrows a front takes as much of it as it is long.
`street.patch` `[[outline or box, [dx, dy]], ...]`: ground that a leaning house covers in the picture, taken from the picture dx, dy away (Bank).
The sharp ground picture round the house runs into the coarser one of the whole painting over its last 2.5 m (`melt`), so no line shows where it ends;
roofs over ground that was cleaned of painted things wear the uncleaned far picture. A side whose windows are set in by hand is always worn, seen in the painting or not.
`street.clone` (same form) does it in the picture itself, with soft edges, so it also works on land with heights; what stands there then no longer
finds its own roof in the picture (Border's towers, which are drawn as plain drums). Past the edge of the painting the ground goes on for
16 m (`street.rim`) in the colours it had there, and over those metres everything fades into the haze: the whole painting shows, and things may stand right up to its edge. `street.lens` `[how fully 0-1, at most]`: how much of the art's
darkening towards its edges is lifted, `[0.5, 1.7]` if not given.
Some kinds of `paths` are for the far surroundings: `["roofed", 0, outline, eaves height, "#walls", lift, rise]` is a house whose roof wears its
picture, flat, or with a rise and four corners a ridge from the middle of the first side to the middle of the third; `["woods", 0, outline, height]`
is a stretch of wood, crowns side by side under the picture; `["vines", width, points, height]` a row of vines or a rough hedge (Villa). With `street.camera`, given on its true foot, a `roofed` house also wears its
picture on the walls that camera sees (or give it a camera of its own `[x, y, height]` as the last entry, after lift and rise, and its outline as DRAWN: the build brings it to its foot, Clubhouse); the camera's height counts from the ground at 0, so do not use it for houses down in a valley.
Neither is cut up on sloping land. Trees and palms beyond the near picture are built with far fewer leaves.

`street.py` draws the street picture on those pixels with a grid and the items; `audit.py` lists likely
mistakes in a built model (blocked doorways, items in walls, bare rooms).

At 0 degrees the back of a seat, headboard, cistern or cabinet, the FRONT of a vehicle, and the TOP of a
stair point up the image. 90 turns that to the right, 180 down, 270 left.

Item types: desk table round(table) counter bench sofa armchair chair stool bed pooltable piano
cabinet(0.9 m) shelf(2 m, with goods) rack(server) locker tall(fridge, wardrobe, vending; door on the side away
from the back) crate pallet barrel partition(1.35 m) box(any plain block, give a height) toilet sink(.6 m and more is a cupboard with doors; with a lift it is let into a counter) bath
heap(clothes, rags: a soft mound under the picture) potted(house plant in a clay pot) bin(open waste bin or bucket) half(half-round, straight side at the back: a table on legs, or with a height a solid basin) tub(chair with a round seat and a curved back) urn(big urn lying on its side, mouth at the back) lampion(hanging lantern with lit glass) piano(the player sits at the front; deep = a grand, its straight side on their left, with a height its lid stands open that wide; shallow = an upright) trophy(stuffed animal's head, back to the wall) bare(tree without leaves: x, y is the foot of its trunk) cannon(old gun on a ship's carriage, muzzle at the top) pickup(short cab, covered bed) dish(satellite dish seen as an ellipse w x d from above: the flatter, the steeper it stands) glass(pane in a steel frame, w along it) ivy(wall or hanging board grown over with plants, back to the wall) chandelier(height = its bulbs over the floor) globes(hanging ring of six white globes) folded(a closed parasol, standing) globe(round wall lamp, back to the wall, height of its middle; a depth over 1.4 widths is the length of its bracket) lamp(floor or table lamp) pendant(hanging lamp, height of its lower edge) vault(round strongroom door standing open) broken(a lantern without its glass) capsule(tank or missile with round ends, lying along its depth) boat(inflatable, bow at the top) forklift(forks at the top) helicopter(x, y = the rotor's hub, width across the rotor, depth nose to tail, nose at the top) trailer(flat cart, drawbar at the top) bicycle(front wheel at the top) pot(clay) leaves(loose twigs and creepers, height = their spread; the floor shows through) monitor(on a desk) screen(on a wall) dome drum(cylinder) beam(raised slab, height = underside) canopy(beam on four posts) gable hip pyramid shed(roof slopes, height at the ridge; gable's ridge runs along the depth, shed is high at the back) ladder mast(steel lattice on spread feet) lantern(roof light: a box at the back, glass sloping down to the front) plant(box planter) bush tree pine palm(height of the trunk) rubble(debris heap) rock(mound; several make a cliff) pipe(lying along its depth) parasol car estate van truck swat(armoured police van) bike(motorbike) ball(plain sphere, for round bushes and fruit) vine(climber lying on a pergola or a roof edge) horn(loudspeaker lying down, mouth at the top) smoke(column rising from the bottom end of its box to the top end; height = rise). A police car's `height` says where its light bar has red: 1 left, 2 right. A pooltable's colour is its rim, the cloth keeps the picture. A dome wears its picture, ribs and all, unless given a colour.
airframe(cabin of an aircraft, nose at the top) wing(w = span) pod(engine) container(shipping container, corrugated) cart(hand trolley, handle at its back) house(see `street.camera`)
corner(roof where two `shed`s meet at a corner of the house, highest at the bottom right) arched(barrel roof of corrugated sheet, its axis along the depth: the height is its rise, the lift that of its eaves) 
A `dome` outdoors in its own colour, taller than 1.5 times its width, is a cypress. Crates, cabinets, shelves, tables, stools, partitions,
plants, rubble and baths also take a height; without one they have their usual size (the one in brackets, or `TOPS` in `lean.py`).
For anything else use `box` with the right height. Flat tops show the floor photo, so an item placed
exactly over its picture looks right by itself.

Stairs, one entry per straight flight or landing. `from`/`to` are fractions of a storey, on the floor
where the stair STARTS:

    {"kind":"flight","x":..,"y":..,"w":width,"l":run length,"rot":0,"from":0,"to":0.5}
    {"kind":"landing","x":..,"y":..,"w":..,"l":..,"at":0.5}
    {"kind":"arc","x":centre,"y":centre,"r0":..,"r1":..,"a0":start deg,"a1":end deg,"from":0,"to":1,"color":[r,g,b]}

Arc angles are clockwise from the right (90 = down). The floor above needs a `voids` box over the
stairwell and a `norail` box where the stair comes out. Outdoor stairs work the same way.

Where a hole in the floor (stairs, a hall, a shaft) looks down on the wall tops of the floor below, those tops wear the upper floor's own picture (`tops`),
as in the drawing. Doors and windows carry the drawing's marks on top of their walls (`signs`): a dark slot, with a tick or two across it for a door. Slots and
ticks are read out of the drawing at each opening, so they are also a check that a window is a window.
On floors seen at an angle the sides of boxes, cabinets, counters, shelves, crates and the like take the tone of their painted front (`fronts_seen`), not of their top.
Treads and landings wear the picture of the stairs and take the colour of their sides from it (`"color"` sets another).
A stair outside 1F's floor picture wears the street's. Flights that climb less than 0.7 m get no handrail; `"rail"` true or
false decides otherwise, and `"plain": true` leaves the treads in the plain `color` (Labs' outdoor stair, whose picture is black). An `arc` gets stone sides, a wooden rail and posts, and shows its `color` on the treads too (a carpet). `color` is `[r,g,b]` here, not `"#rrggbb"`.


## What rooms look like: `rooms`

The last key of a map's props says what the walls of each room are made of and what kind of shelf, desk, cupboard or stairs stands there (`rooms.py`, called at the end of the build). Shapes and
places never come from it: it only gives surfaces and fronts to what is there. The finishes were chosen after Ubisoft's own pictures of the maps and picture guides; rooms no picture shows (see OPEN-POINTS.md)
wear what the rooms beside them wear. Coordinates are 1F pixels.

| key | value |
|---|---|
| `trim` | `{"door": "#rrggbb", "window": ..., "beam": ...}`: frames of doors and windows, beams over open passages |
| `kinds` | `{name: {"up": [material, "#rrggbb", {options}], "low": [...], "h": height of the lower part, "rail": colour of the strip between them, "skirt": skirting board, "bands": [[height, width, "#rrggbb"], ...]}}` |
| `"<floor>"` | `{"*": kind of every other room, "<label>" or "@x,y": kind of that room, "faces": [[kind, x0, y0, x1, y1], ...], "inside": [rooms], "pillars": 0}`. `"a\|b"`: a for solid walls, b for breakable ones. `faces`: single walls whose face lies in that box (with a last `"pillars"` only posts, round or square, up to .8 m). `inside`: rooms whose walls were taken for outer ones. Boxes as high as the room are clad like its walls unless `pillars` is 0 |
| `looks` | `{"<floor>": {"*", "<label>", "@x,y" (the room there) or "@@x,y" (the one thing there): {type: look}}}` |
| `stairs` | `{"kinds": {name: {tread, riser, side, post, hand: colours, "rail": "bars", "cables", "solid", "panes" or "none", "open": no risers, "fat": stone balusters}}, "<floor>": {"*" or "@@x,y": name}}` |

Materials: `plaster` (`worn`: how much has fallen off, `under`: what shows there), `brick`, `stone`, `rubble`, `ashlar`, `blocks`, `concrete`, `boards` and `corrugated` (`lying`), `panel`, `paper` (`look`: stripes or damask), `tile`,
`marble`, `metal`, `osb`, `shell` (Labs' white plates), `bars` (coloured light strips); `s` is the size of one piece in metres.
Looks: shelf `plain books files archive bins cartons jars bar clothes cubes` (`cubes`: a room divider with square holes), cabinet `plain wood glass filing kitchen`, desk `office exec work lab`, counter `wood steel display`, rack `server guns`, box `steel`.
`python rooms.py <model folder> <props.json> rooms.png` draws every room it finds with its number and names; a name that fits no room is reported by the build.

## props/exact/<map id>.json: measured walls and openings

Bullet marks in recorded matches lie on the true faces of walls, frames and sills, and feet show the lanes through the doors.
Per floor, in the model's metres: `faces` `[nx, ny, d, from, to]` (a wall face n . p = d), `doors` `[x, y, degrees, width, (head)]`,
`windows` `[x, y, degrees, width, (sill, head)]`, `thin` and `thick` (usual walls). `exact.py` moves every face of the drawn walls to
its true place: to the measured one, else in line with one, else to the other side of its wall, else to the usual thickness. An
opening takes the thickness of the wall it is in, a gap beside a door that is narrower than drawn is closed with wall, and folds where two faces cross
are cut. Walls a few degrees askew are squared unless they are drawn slanted over more than 0.6 m, a face that goes on with another offset gets a
real step, and an outline that would cross itself stays back only at that corner (`settle`). Outer walls drawn within 0.1 m of each other on two
floors go into one plane (`flush`), as do the sides of openings. Openings deeper than wide are known by their wall's direction (`deep`).
`flights` holds measured stairs in metres. No object is added or removed; furniture that stood against a wall follows it, and so do cameras, extinguishers and pipes. Where a part of the
floor above lies lower (`split`), the walls below are cut at its edge and end lower there (`lowered`). `DRAWN=1 python3 build_model.py ...` builds the walls as drawn, for comparison and
for measuring again. The files hold no names and nothing of the matches but these numbers. `props/ground` (heights of the land) was measured in the same way.

No wall comes out thinner than 0.13 m: if both its sides end up closer than that, the less certain one went in line with a face of something else and follows the other side at the usual thickness.
What ended at a wall in the drawing ends at it still: breakable walls, beams and wall ends go on to a wall that was moved back or made thinner, and a slit
beside an opening is filled with wall (`reach`). Skins and spurs thinner than 12 mm are taken off (`shave`).
A wall's side with none of its storey's floor before it, outside everything the walls enclose, wears the facade's finish and not a room's (`faced`).
Marks at the same depth over a short stretch may lie on something that hangs on the wall: the wall is the plane that gets marks along most of its length.

How to measure: a player's middle never comes nearer than 0.29 m to a wall or to an object's side. A real wall is therefore an empty band as wide
as the wall plus 0.58 m, and a free-standing object an empty rectangle with 0.29 m to spare on each side. Marks on a rope's wall show the outer face (climbers hang 0.17 m in front of it).

More keys per floor, each only where something was measured:

- a door with six numbers, `[x, y, degrees, width, drawn x, drawn y]`: it lies so far from the drawing that it must be known by where it was drawn.
  (Five are a door with its own head; a window's fifth and sixth are always sill and head.) What is left of a wall inside any opening is cut out (`carve`)
- `outer`: thickness of the outer walls, where the drawing's is far off (Lair draws them 0.9-1.2 m thick, they are 0.34)
- `shut`: middles of doors nobody can pass; the wall behind them stays
- `gone`: `[x0, y0, x1, y1, (lintel)]`: walked through in many matches, so no wall stands here; with lintel the wall goes on above the opening
- `round`: `[x, y, radius, drawn x, drawn y]`: a round column with its measured middle and radius (Bank's lobby)
- `drift`: `[dx, dy]` or `[dx, dy, cx, cy, kx, ky]`: the painted floor and its furniture lie off the walls by dx, dy metres, growing by kx, ky per metre from cx, cy. Both are moved
- `objects`: single things measured on both sides, by their place after the drift, with their own shift on top of it

`street`, beside `floors`: the same six numbers for the painted surroundings, and `seam`: over how many metres from the house the shift grows from nothing to its full size.
`stray.py` moves the things in the street, their pictures, paths, cleaned places and the painted ground alike; the house stays, and so do heights measured by footsteps, which are true already.
Only Bank, Border, Labs and Fortress have it: there it also brought things nearer to their measured place that were left out of the fit; on the other five it did not.
`hills.py` leaves out measured heights that lie on top of a thing at least 1.2 m high in the street: those are its roof, not the ground.

## Reading the art

- The models must match the game: nothing added, nothing left out, windows as windows and doors as doors.
  Check every floor with `openings.py` and `tiles.py` against the art before calling it done.
- On a floor with `lean`, the coloured strip beside a wall is the wall's face, with its posters, lamps and
  panels. It is not a cabinet, shelf or locker.
- A door is a dark line in the white wall with short white ticks across it: one for a single door, two for
  a double. A window is the same line without ticks. A plain gap in a wall is an open archway: leave it.
  Kafe's two street doors (Reception and Bakery) have no ticks; twice a window's width, with paving or a
  step outside. Run `walk.js` after changing openings: a map nobody can walk into has a door built as a window.
- **Indoors on foot**: every ceiling is plaster lit by the colours of the floor below it (`ceiling()`); the drawings never show
  one, so its look is assumed. The upper face of each floor, the roof and the ground keeps the sun out. Under a roof the light
  rises and floors throw some back (`free.indoors`). Names, sites and cameras show only when nothing stands in between.
- The same picture in several rooms, turned but otherwise identical and with furniture over its edges, is a
  rug, however solid it looks (Chalet's framed dark squares).
- A strip that crosses over a counter, or joins another at a post, hangs overhead: a `beam`, not a `lowwall`.
- Ground heights: count the treads of outdoor steps (0.19 m each); a Basement door or garage that opens outdoors, or
  a ladder that starts on the Basement's drawing, puts the ground there a storey down; ground a floor's picture lights is level with it.
- Low steps indoors on a floor with `lean`: measure the wall faces on both sides of them. Where one side's walls reach farther in
  by the same share all along, that side's floor is really lower: use `split`. The Basement below it goes down by the whole-map key
  `"sunk"`, and the ground outside its doors by `street.hills`.
- White, flat, sharp-edged shapes are walls or pillars. Soft-edged white is light: not a wall.
- A ladder symbol stands beside the ladder, not on it, on every floor that sees it: the ladder runs from the
  lowest floor with an up arrow to the lowest with a down arrow. Look for its rails at the roof edge near by.
- Tall things lean away from the middle of the map: a tank's top is drawn beside its foot, and a wall's face beside the wall.
  Place an object by its foot, and don't build what hangs on such a wall face as furniture.
- Parts of a building that are closed off for good are plain white in the drawings. They become solid wall; the build gives
  their tops a hatched field (`closed` in `model.json`), so that nothing has to be entered for them.
- Paper litter, rugs, floor stains and light patches are not furniture.
- `trestle` is a police barricade: a lettered beam `w` long on two A-frames, `deg` the direction of the beam. `cone` is a traffic cone on its square foot;
  with `d` well over `w` it lies on its side, its foot at the back.
- `boulder` is a rounded stone half sunk in the ground under its own picture, `gull` a gliding sea bird (`w` from tip to tip, the lift
  its height over the ground, `blank` the painted one).
- `antenna` is a microwave dish with a cone on its other side: `w` its width, `d` the length of the cone, `deg` where the rounded
  side looks, the height its top. Tall things on a roof lean outwards in the drawing: Lair's two aerial masts look like a beam
  lying on the roof with a red dot at its end, which is the warning light on top of the mast.
- `pilaster` (street only) is a `box` that belongs to the outer wall. Other outdoor items near a wall are moved along with it;
  this one stays at its true place (the pale pillars of Kafe's front).
- A thin `box` in mid-air (lift .3 to 1.8 m, no thicker than .4 m) that touches nothing is moved up to .3 m onto the nearest wall.
  Use a `girder` for flanges and other strips that must not move.
- `glass` deeper than .4 m is a glass roof, the height its top.
- `frame` is a framed picture on a wall: its depth is how far the top leans out, its colour the canvas, the lift its lower edge.
- Lamps hang under the ceiling or on a wall: `pendant`, `chandelier`, `globes`, `globe`, or a small `box` or `drum` in its own colour
  with a lift of 1.9 m or more. Their picture is wiped off the floor below. A round `bush` that hangs above 1.5 m is a hanging basket. A `box`, `drum`, `ball` or `bush` that hangs higher
  than 1.8 m and touches nothing gets a bracket to the wall beside it or a rod to the ceiling by itself (`hold` in `build_model.py`).
- The same goes for beams and canopies in their own colour (`#rrggbb`) and for palm crowns: without a colour a beam wears its
  picture and the floor below keeps it as well, so give every beam that hangs over open floor a colour.
- A stair whose treads are dark or hidden in the art can take them from a lit part of the floor: `"drawn": [x, y, w, l]`.
- Doors and wide archways on a floor with `lean`: the wall's face is painted over the floor behind them. The build finds both (a gap
  between two ends of one wall that stands free on both sides; a gap up to 66 pixels wide may also end in a corner) and lays clean
  floor there, so an opening that looks torn has usually been read as something else.
- Floor that a wall, a piece of furniture or a painted archway hides (`refill` in `lean.py`) is laid cell by cell from the edge of
  what is seen, each cell the piece of the same room's floor that goes on best (`quilt`), and then evened out in brightness (`even`).
  With `MAP3D_CACHE=<folder>` set, floors that did not change since the last build are taken from there.
  It invents nothing, so where a whole corner is hidden (under Lair's dock plant) lay it by hand with `mend`.
- A wide chandelier only has its bulbs and hub wiped off the floor, so that the rug under it stays whole.
- Extinguishers and cameras are symbols on the map. One over a void belongs to the floor below and is left out above.
- In the 1F view a `platform` lifted over an `open` part of the street is left out with the roofs.

Touch screens have no keyboard: in freecam and on foot a stick under the left thumb moves, a finger on the picture looks around, two buttons go up and
down. The shining parts of lamps have a vertex colour above 1 (`lit` in `viewer.html`), so they look bright in any light without being a light.

A device that draws fewer than 25 pictures a second gets a coarser picture while the view moves (down to 0.75 pixels per point, in steps) and the
sharp one again once it stands still: `sharpness()` and the end of `tick()`. Each map starts sharp.

A car without a colour of its own is painted like its bonnet or roof in the art (`METAL` in `build_model.py`), a police car like the lit half of its roof. A colour
ending in `+` ("#86692a+") paints only the sides: the top still wears its own picture.

## Ground that is not flat

- `street.hills` (hills.py): `points` [x, y, height above 1F in metres] wherever the art tells the height, `rest` for the
  far ground, `open` for outlines of stairwells outside 1F's floor. The house gets outer walls down to the ground, left open
  at the Basement's doors and breakable walls, and what stands in the street moves with it. Chalet uses this.
  Ground may also lie above 1F's floor (Lair's west side, level with 2F): it is held back by a wall along 1F's edge.
  `covers`: outlines of paving that runs on over rooms of 1F a storey up, seen from 2F's view on; give the same area to
  `street.art` so that it has the street's picture. What stands on raised ground is left out of 1F's view.
  `caves`: `[{"pts": outline, "z": [[x, y, height], ...], "lip": m, "cliffs": [[x0,y0,x1,y1], ...]}]`, rock over yards and
  passages that are open in 1F's picture but covered in the street's. Only Whole map shows it. Its edge hangs down by `lip`,
  or to the ground inside the boxes `cliffs`; `edge` is that edge's colour. Needs the same area in `street.art` (Lair).
  `lands`: `[[outline, height, roll], ...]` for country with cliffs, out to the end of the far picture. The ground is level
  inside each outline and falls or climbs over bare rock between them; later ones lie on top. Height `null` keeps the surface
  through `points`, `"free"` lets go again (a rock: its foot `"free"`, inside it its top with a height). `roll` (optional)
  makes the ground wave by so many metres. The house needs one land of height 0 under all its outer walls. Fortress, Labs,
  Chalet, Lair and Border use this. Heights come from shadows: how far one lies from what casts it, against a thing of
  known height. Where that fails, use the picture's perspective (Border): modules of a wall jog sideways where the ground
  steps up, and a straight roof looks bent wherever its height changes. A height may also be a list of points of its own,
  `[[x, y, height], ...]`: a smooth surface through these alone, such as a climbing road. `step`: size of the near grid's
  squares in metres (1 unless given).
  `lifted: true` with `street.camera`: things and spawns are written down where they are painted and moved to where they
  stand at the ground's height; the ground and all tops wear what the camera saw there. Things inside a `hang` outline keep
  their place, so give their true foot. `lean`: outlines whose things tilt with the ground as one (a bus built of boxes).
  `slopes`: `[[outline, metres risen per metre east, per metre north], ...]` tilts the things inside, whatever lies below
  (a roof over a flight of steps). Vehicles standing alone need neither: they rest on their wheels by themselves.
  `street.camera` `[x, y, height]`: where the street's picture was taken from. Outlines are then given as drawn and moved to where
  they lie, and slopes wear the picture as that camera saw it. To measure it: the visible walls of small buildings point
  to x, y; how the shift between a thing and its shadow grows over the picture gives the height.
  `decks`: `[[outline, hole, ...], ...]`, paving level with 1F that ends in a wall down to the land, or with `deck_thick`
  (metres) in a slab the land runs on under. `below`: two boxes of clean ground (slope, lowest) for land the deck hides, and if wanted two more:
  a part of it that lies in daylight and the ground it wears (Labs' beach, seen through gaps in the deck);
  `hang`: outlines whose things belong to the deck though they stick out over its edge (Labs).
  `hang` also works without decks: inside it all heights count from 1F's level, so stairs down a quay can be stacked from
  `platform`s with a negative lift. `rock`: how rough slopes are, 1 for bare rock, about .1 for a built embankment (Kafe).
  Tops below 1F's level wear the street's picture as its camera saw it; place them where they lie, not where they are drawn:
  x = Fx + (drawn x - Fx) * (1 + depth / camera height), and the same for y.
- `street.open`: holes in flat ground, outlines or circles [x, y, radius]. With a `ramp` item (climbs the way it is turned,
  height = its rise, lift = its low end) that makes a drive down to a garage. Bank uses both.
- A room half below the street (under Nighthaven Labs' helipad): `street.open` for its outline, thin boxes on 1F for its
  floor, `lowwall`s with a lift (`[type, width, points, height, colour, lift]`). What stands over the opening shows only in
  the whole map.
- Street trees and palms (`tree`, `palm`, without a colour of their own): their painted crowns are taken off the ground, so fit
  x, y, w, d to the crown as painted. A tree's crown is kept in `crowns.webp` and worn by the model; palms have fronds of their own, in the colour the
  crown is painted (`palm_tints`) unless the item has one.
  Where the art shows a tree's trunk leaning away, x, y is its foot and a tenth value holds the middle of the painted crown:
  `["tree", x, y, w, d, 0, height, null, 0, [x, y]]`.
- `street.art` keeps the street's own art inside a box (a roof over a 1F room); `street.blank` (boxes, or `[width, [[x,y],...]]` for a band along a line) paints out things that
  the picture shows but that don't belong on the ground; it wins over `street.art`. Give every roof on posts, beam and high pipe a
  `blank` of its own outline, or it is seen twice: once in the air, once on the ground. What hangs more than 2.2 m over a blank
  without a colour of its own keeps the picture as it was.
- A tree whose middle lies over a room of 2F shows only in Whole map (Lair's loading bay).
- Items on a roof with a lift below -2.5 stand on a lower roof: they show from 2F's view on (Villa's tiled porches).
