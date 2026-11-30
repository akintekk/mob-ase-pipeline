-- tools/rafa_mobs/ase_builder.lua
-- Aseprite batch assembler: spec JSON + per-animation sheets -> one tagged .ase.
-- Invocation (frozen by design_docs/rafa-mob-ase-pipeline.md, Chunk 1):
--   aseprite -b --script-param spec=<abs spec.json> --script-param out=<abs out.ase>
--     --script tools/rafa_mobs/ase_builder.lua
-- --script-param must precede --script or app.params reads nil.
-- Spec: { frame_w, frame_h, frame_duration_ms, layer_name, animations[{tag,sheet,frames}] }

local function fail(msg) error("ASE_BUILDER: FAIL " .. tostring(msg), 0) end

local function read_all(path)
  local f = io.open(path, "rb")
  if not f then return nil end
  local data = f:read("*a")
  f:close()
  return data
end

-- JSON numbers arrive as floats; Aseprite's image/frame APIs want integers.
local function integer(value)
  if type(value) ~= "number" then return nil end
  return math.floor(value + 0.5)
end

local spec_path, out_path = app.params["spec"], app.params["out"]
if type(spec_path) ~= "string" or spec_path == "" then fail("missing --script-param spec=") end
if type(out_path) ~= "string" or out_path == "" then fail("missing --script-param out=") end

local raw = read_all(spec_path)
if not raw then fail("cannot read spec: " .. spec_path) end
-- json.decode returns an opaque JSON value, not a Lua table, but its fields are
-- reachable with dot/bracket indexing.
local decoded_ok, spec = pcall(json.decode, raw)
if not decoded_ok or spec == nil then fail("invalid spec JSON: " .. spec_path) end

local layer_name, animations = spec.layer_name, spec.animations
local frame_w, frame_h = integer(spec.frame_w), integer(spec.frame_h)
local duration = integer(spec.frame_duration_ms)

if not frame_w or frame_w < 1 then fail("bad spec.frame_w: " .. tostring(spec.frame_w)) end
if not frame_h or frame_h < 1 then fail("bad spec.frame_h: " .. tostring(spec.frame_h)) end
if not duration or duration < 1 then
  fail("bad spec.frame_duration_ms: " .. tostring(spec.frame_duration_ms))
end
if type(layer_name) ~= "string" or layer_name == "" then
  fail("bad spec.layer_name: " .. tostring(layer_name))
end
if animations == nil or #animations < 1 then fail("spec.animations is empty") end

local sprite = Sprite(frame_w, frame_h)
while #sprite.layers > 1 do sprite:deleteLayer(sprite.layers[#sprite.layers]) end
local layer = sprite.layers[1]
layer.name = layer_name

-- Aseprite 1.3.18.6 numbers newCel()/newTag() frames from 1 and refuses frame 0,
-- so the frame-0 cel that Sprite() already created is reused and drawn into.
local root_cel = sprite.cels[1]
if not root_cel or root_cel.image.width ~= frame_w or root_cel.image.height ~= frame_h then
  fail("cannot prepare frame 0 cel for " .. frame_w .. "x" .. frame_h)
end

local ranges = {}
local frame_index = 0

for a, anim in ipairs(animations) do
  local tag, sheet_path = anim.tag, anim.sheet
  local count = integer(anim.frames)
  if type(tag) ~= "string" or tag == "" then fail("animation #" .. a .. ": missing tag") end
  if type(sheet_path) ~= "string" or sheet_path == "" then fail(tag .. ": missing sheet path") end
  if not count or count < 1 then
    fail(tag .. ": zero or invalid frame count " .. tostring(anim.frames))
  end

  local probe = io.open(sheet_path, "rb")
  if not probe then fail(tag .. ": sheet not found " .. sheet_path) end
  probe:close()

  local sheet = app.open(sheet_path)
  if not sheet then fail(tag .. ": cannot open sheet " .. sheet_path) end
  if #sheet.frames < 1 or #sheet.cels < 1 then
    fail(tag .. ": sheet has no image " .. sheet_path)
  end

  local source = sheet.cels[1].image
  if source.height ~= frame_h then
    fail(string.format("%s: sheet height %d != frame_h %d (%s)",
      tag, source.height, frame_h, sheet_path))
  end
  if source.width % frame_w ~= 0 then
    fail(string.format("%s: sheet width %d not divisible by frame_w %d (remainder %d) (%s)",
      tag, source.width, frame_w, source.width % frame_w, sheet_path))
  end
  if count * frame_w > source.width then
    fail(string.format("%s: %d frames need %dpx but sheet is %dpx wide (%s)",
      tag, count, count * frame_w, source.width, sheet_path))
  end

  local first = frame_index
  for i = 0, count - 1 do
    -- 1.3.18.6 ignores drawImage()'s source rectangle, so the frame window is
    -- selected by shifting the sheet left; the canvas clips the overflow.
    local offset = Point(-i * frame_w, 0)
    if frame_index == 0 then
      root_cel.image:drawImage(source, offset)
    else
      local image = Image(frame_w, frame_h, ColorMode.RGB)
      image:drawImage(source, offset)
      sprite:newEmptyFrame()
      sprite:newCel(layer, frame_index + 1, image, Point(0, 0))
    end
    -- 1.3.18.6 Frame.duration is in seconds, so the manifest's ms divide by 1000.
    sprite.frames[frame_index + 1].duration = duration / 1000
    frame_index = frame_index + 1
  end

  ranges[#ranges + 1] = { name = tag, from = first, to = frame_index - 1 }
  sheet:close()
end

for _, range in ipairs(ranges) do
  local tag = sprite:newTag(range.from + 1, range.to + 1)
  tag.name = range.name
end

local saved, save_err = pcall(function() sprite:saveAs(out_path) end)
if not saved then fail("cannot save " .. out_path .. ": " .. tostring(save_err)) end

print("ASE_BUILDER: PASS")
