-- Builds the gym, the cast and the screens once on the server, then sets StoryReady.
-- client.luau (LocalScript) owns the camera, captions, acting and all timing.
local Players = game:GetService("Players")
local RS = game:GetService("ReplicatedStorage")
local Lighting = game:GetService("Lighting")

local V, CF, C3 = Vector3.new, CFrame.new, Color3.fromRGB
local HALF_PI = math.pi / 2

-- Roblox-created catalog items. Each was checked against economy.roblox.com (AssetTypeId + Creator "Roblox").
local HAIR = {
	noah = 3814456274,      -- Brown Spiked Hair (41)
	zara = 3814496544,      -- Straight Brunette Hair (41)
	tyler = 3814450142,     -- Black Spiked Hair (41)
	principal = 3814481268, -- Straight Auburn Hair (41)
}
local FAN_HAIR = { 564451259, 2830382352, 7193454569, 1744033107, 2907260402, 3756397350, 62724852, 1744121083 }
local SHIRT = {
	noah = 398635081,       -- Blue Plaid Shirt (11)
	zara = 382537702,       -- Teal Shirt (11)
	tyler = 144076358,      -- Blue and Black Motorcycle Shirt (11)
	principal = 4047884939, -- My Favorite Pizza Shirt (11)
}
local FAN_SHIRT = { 3670737444, 144076436, 382537085 } -- Simple Pattern (11), Grey Striped w/ Denim Jacket (11), I <3 Pizza (11)
local PANTS = 398635338 -- Ripped Skater Pants (12)
local SKIN = { C3(255, 204, 153), C3(234, 184, 146), C3(194, 140, 100), C3(141, 85, 36), C3(255, 220, 177) }

-- Expression -> Face asset id (AssetTypeId 18). Empty on purpose: no verified id yet.
-- Fill in ids here; the client then swaps Head decals. Until then every expression uses the default face.
local FACE_ASSET = {}
local EXPRESSIONS = { "neutral", "happy", "shocked", "worried", "smug" }

local function make(class, props, parent)
	local o = Instance.new(class)
	for k, v in pairs(props) do
		o[k] = v
	end
	o.Parent = parent
	return o
end

local function block(parent, name, size, cf, color, material)
	return make("Part", {
		Name = name, Size = size, CFrame = cf, Color = color,
		Material = material or Enum.Material.SmoothPlastic,
		Anchored = true, TopSurface = Enum.SurfaceType.Smooth, BottomSurface = Enum.SurfaceType.Smooth,
	}, parent)
end

-- A part with one SurfaceGui per listed face; the client writes into Display > Value.
local function screen(folder, name, size, cf, faces)
	local p = block(folder, name, size, cf, C3(12, 12, 16))
	for _, face in ipairs(faces) do
		-- TextScaled stops at 100px, so keep the canvas small enough for it to fill the board.
		local g = make("SurfaceGui", { Name = "Display", Face = face, LightInfluence = 0,
			SizingMode = Enum.SurfaceGuiSizingMode.PixelsPerStud, PixelsPerStud = 14 }, p)
		make("Frame", { Name = "BG", Size = UDim2.fromScale(1, 1), BackgroundColor3 = C3(12, 12, 16), BorderSizePixel = 0 }, g)
		make("TextLabel", {
			Name = "Value", Size = UDim2.fromScale(0.94, 0.86), Position = UDim2.fromScale(0.03, 0.07),
			BackgroundTransparency = 1, Font = Enum.Font.GothamBlack, TextScaled = true,
			TextColor3 = C3(255, 255, 255), Text = "0",
		}, g)
	end
	return p
end

-- ---------- Lighting ----------
Lighting.ClockTime = 14.5
make("BloomEffect", { Intensity = 0.35, Size = 28, Threshold = 0.9 }, Lighting)
make("ColorCorrectionEffect", { Saturation = 0.25, Contrast = 0.1, TintColor = C3(255, 236, 214) }, Lighting)
make("SunRaysEffect", { Intensity = 0.06, Spread = 0.6 }, Lighting)

-- ---------- Gym ----------
local gym = make("Model", { Name = "Gym" }, workspace)
local screens = make("Folder", { Name = "Screens" }, gym)
local WOOD, WHITE, GREY = C3(196, 136, 78), C3(245, 245, 245), C3(150, 155, 165)
local BLUE, GOLD = C3(38, 96, 190), C3(230, 190, 60)

block(gym, "Floor", V(120, 1, 80), CF(0, -0.5, 0), WOOD, Enum.Material.WoodPlanks)
block(gym, "CourtWood", V(60, 0.05, 24), CF(0, 0.025, 0), C3(214, 160, 96), Enum.Material.WoodPlanks)
for _, l in ipairs({
	{ V(60, 0.02, 0.4), V(0, 0.07, 12) }, { V(60, 0.02, 0.4), V(0, 0.07, -12) },
	{ V(0.4, 0.02, 24), V(30, 0.07, 0) }, { V(0.4, 0.02, 24), V(-30, 0.07, 0) },
	{ V(0.4, 0.02, 24), V(0, 0.07, 0) },
}) do
	block(gym, "CourtLine", l[1], CF(l[2]), WHITE)
end

-- Ceiling, neon light strips, back and side walls.
block(gym, "Ceiling", V(120, 1, 80), CF(0, 30.5, 0), GREY).CastShadow = false -- or the room is dark
for i = -2, 2 do
	block(gym, "Light", V(4, 0.4, 50), CF(i * 20, 29.6, 0), WHITE, Enum.Material.Neon)
end
block(gym, "BackWall", V(120, 30, 1), CF(0, 15, -40.5), C3(225, 220, 205))
block(gym, "LeftWall", V(1, 30, 80), CF(-60.5, 15, 0), C3(225, 220, 205))
block(gym, "RightWall", V(1, 30, 80), CF(60.5, 15, 0), C3(225, 220, 205))
-- Front wall with a doorway at x -18..-10 (lintel above it).
block(gym, "FrontWallL", V(42, 30, 1), CF(-39, 15, 40.5), C3(225, 220, 205))
block(gym, "FrontWallR", V(70, 30, 1), CF(25, 15, 40.5), C3(225, 220, 205))
block(gym, "Lintel", V(8, 22, 1), CF(-14, 19, 40.5), C3(225, 220, 205))
-- Door halves start closed; the client slides them open.
local doorL = block(gym, "DoorL", V(4, 8, 0.6), CF(-16, 4, 39.6), C3(120, 80, 50))
local doorR = block(gym, "DoorR", V(4, 8, 0.6), CF(-12, 4, 39.6), C3(120, 80, 50))
doorL.Name = "DoorL"
doorR.Name = "DoorR"

-- Windows: glass panes on the walls.
for _, z in ipairs({ 2, 18 }) do block(gym, "Window", V(0.3, 9, 5), CF(-59.6, 14, z), C3(170, 220, 255), Enum.Material.Glass) end
for _, z in ipairs({ -22, -8 }) do block(gym, "Window", V(0.3, 9, 5), CF(59.6, 14, z), C3(170, 220, 255), Enum.Material.Glass) end
for _, x in ipairs({ -45, 45 }) do block(gym, "Window", V(8, 10, 0.3), CF(x, 14, -39.6), C3(170, 220, 255), Enum.Material.Glass) end

-- Team banners on the back wall, either side of the windows.
block(gym, "BannerNavy", V(6, 12, 0.3), CF(-52, 19, -39.8), C3(28, 55, 120))
block(gym, "BannerGold", V(6, 12, 0.3), CF(52, 19, -39.8), GOLD)

-- Blue lockers along the left wall.
for i = 0, 8 do
	block(gym, "Locker", V(1.2, 8, 2.2), CF(-59.4, 4, -36 + i * 2.4), BLUE)
end

-- Hoops at both ends of the court.
for _, s in ipairs({ -1, 1 }) do
	local bx = s * 29.5
	block(gym, "Backboard", V(0.3, 4.5, 6.5), CF(bx, 10.5, 0), WHITE)
	block(gym, "Pole", V(0.6, 10, 0.6), CF(bx + s * 1.2, 5, 0), C3(90, 90, 95))
	local rim = block(gym, "Rim", V(0.4, 3.2, 3.2), CF(bx - s * 1.6, 10, 0) * CFrame.Angles(0, 0, HALF_PI), C3(255, 110, 30))
	rim.Shape = Enum.PartType.Cylinder
end

-- Bleachers behind the court: three tiers, higher tiers further back.
local TIERS = { { z = -27, top = 1.0, c = BLUE }, { z = -30, top = 2.4, c = GOLD }, { z = -33, top = 3.8, c = BLUE } }
for _, t in ipairs(TIERS) do
	block(gym, "Tier", V(44, t.top, 2.6), CF(0, t.top / 2, t.z), t.c)
end

-- Scoreboard hangs over the bench (front and back faces both show the number).
screen(screens, "Scoreboard", V(16, 10, 0.8), CF(0, 16.5, -22), { Enum.NormalId.Front, Enum.NormalId.Back })
block(gym, "CableL", V(0.2, 9, 0.2), CF(-6, 25.5, -22), C3(30, 30, 30))
block(gym, "CableR", V(0.2, 9, 0.2), CF(6, 25.5, -22), C3(30, 30, 30))

-- Bench under the scoreboard.
block(gym, "Bench", V(12, 1.2, 2.2), CF(0, 1.2, -19), C3(170, 110, 60))

-- Library corner: desk, monitor, bookshelf.
block(gym, "LibraryDesk", V(10, 3, 4), CF(42, 1.5, -23), C3(110, 70, 40))
local monitor = screen(screens, "LibraryMonitor", V(6, 4, 0.4), CF(42, 5.3, -25.4), { Enum.NormalId.Back })
make("Smoke", { Enabled = false, Size = 3, Color = C3(60, 60, 60) }, monitor)
make("Sparkles", { Enabled = false, SparkleColor = C3(255, 200, 60) }, monitor)
block(gym, "Bookshelf", V(1.5, 12, 12), CF(59, 6, -30), C3(90, 60, 35))
for i = 0, 4 do
	block(gym, "Book", V(0.4, 1.5, 0.8), CF(58.2, 1.5 + i * 2.4, -33 + (i % 3) * 1.2), C3(200, 60 + i * 30, 90))
end

-- Donut on a table by the principal's path.
block(gym, "DonutTable", V(6, 0.6, 4), CF(26, 2.5, -14), C3(120, 80, 45))
local donut = block(gym, "Donut", V(0.8, 2.6, 2.6), CF(26, 3.2, -14) * CFrame.Angles(0, 0, HALF_PI), C3(255, 120, 180))
donut.Shape = Enum.PartType.Cylinder
local hole = block(gym, "DonutHole", V(0.9, 1.0, 1.0), CF(26, 3.2, -14) * CFrame.Angles(0, 0, HALF_PI), WOOD)
hole.Shape = Enum.PartType.Cylinder
for i = 1, 6 do
	block(gym, "Sprinkle", V(0.2, 0.2, 0.5), CF(26 + math.cos(i) * 0.9, 3.7, -14 + math.sin(i) * 0.9), C3(40 * i % 255, 200, 255 - 30 * i))
end

-- Wall screens (all show the number during the "every screen" shot).
screen(screens, "WallLeft", V(0.4, 7, 10), CF(-59.4, 13, -10), { Enum.NormalId.Right })
screen(screens, "WallRight", V(0.4, 7, 10), CF(59.4, 13, 8), { Enum.NormalId.Left })
screen(screens, "WallBack1", V(8, 6, 0.4), CF(-35, 14, -39.4), { Enum.NormalId.Back })
screen(screens, "WallBack2", V(8, 6, 0.4), CF(35, 14, -39.4), { Enum.NormalId.Back })
block(gym, "PolePole", V(0.4, 7, 0.4), CF(-24.6, 3.5, -28), C3(60, 60, 65))
screen(screens, "PoleScreen", V(0.4, 4, 6), CF(-24.2, 7.5, -28), { Enum.NormalId.Right })

-- ---------- Faces (optional) ----------
local FACE_TEX = {}
local function faceTexture(id)
	local d = Instance.new("HumanoidDescription")
	d.Face = id
	local ok, m = pcall(function() return Players:CreateHumanoidModelFromDescription(d, Enum.HumanoidRigType.R6) end)
	local head = ok and m and m:FindFirstChild("Head")
	local decal = head and head:FindFirstChildOfClass("Decal")
	local tex = decal and decal.Texture
	if m then m:Destroy() end
	return tex
end
for e, id in pairs(FACE_ASSET) do
	FACE_TEX[e] = faceTexture(id)
end

-- ---------- Cast ----------
-- Hand-built R6 rig, used only when CreateHumanoidModelFromDescription fails.
local function fallbackRig(name, cf, skin, shirtColor)
	local m = make("Model", { Name = name })
	local function part(n, size, col, off)
		return make("Part", { Name = n, Size = size, Color = col, CFrame = cf * CFrame.new(off),
			TopSurface = Enum.SurfaceType.Smooth, BottomSurface = Enum.SurfaceType.Smooth }, m)
	end
	local root = part("HumanoidRootPart", V(2, 2, 1), skin, V(0, 0, 0))
	root.Transparency = 1
	local torso = part("Torso", V(2, 2, 1), shirtColor, V(0, 0, 0))
	local head = part("Head", V(2, 1, 1), skin, V(0, 1.5, 0))
	make("Decal", { Name = "face", Texture = "rbxasset://textures/face.png", Face = Enum.NormalId.Front }, head)
	local ra = part("Right Arm", V(1, 2, 1), skin, V(1.5, 0, 0))
	local la = part("Left Arm", V(1, 2, 1), skin, V(-1.5, 0, 0))
	local rl = part("Right Leg", V(1, 2, 1), C3(40, 40, 60), V(0.5, -2, 0))
	local ll = part("Left Leg", V(1, 2, 1), C3(40, 40, 60), V(-0.5, -2, 0))
	local function joint(n, p0, p1, c0, c1, parent)
		make("Motor6D", { Name = n, Part0 = p0, Part1 = p1, C0 = c0, C1 = c1 }, parent)
	end
	joint("RootJoint", root, torso, CFrame.new(), CFrame.new(), root)
	joint("Neck", torso, head, CFrame.new(0, 1, 0), CFrame.new(0, -0.5, 0), torso)
	joint("Right Shoulder", torso, ra, CFrame.new(1, 0.5, 0), CFrame.new(-0.5, 0.5, 0), torso)
	joint("Left Shoulder", torso, la, CFrame.new(-1, 0.5, 0), CFrame.new(0.5, 0.5, 0), torso)
	joint("Right Hip", torso, rl, CFrame.new(1, -1, 0), CFrame.new(0.5, 1, 0), torso)
	joint("Left Hip", torso, ll, CFrame.new(-1, -1, 0), CFrame.new(-0.5, 1, 0), torso)
	make("Humanoid", {}, m)
	return m
end

local cast = make("Folder", { Name = "Cast" }, workspace)

-- o: hair, shirt, skin, shirtColor. Root is anchored; limbs hang off it through Motor6Ds.
local function spawn(name, pos, dir, o)
	local cf = CFrame.lookAt(pos, pos + dir)
	local model
	local ok = pcall(function()
		local d = Instance.new("HumanoidDescription")
		d.HairAccessory = tostring(o.hair)
		d.Shirt = o.shirt
		d.Pants = PANTS
		d.HeadColor = o.skin
		d.LeftArmColor = o.skin
		d.RightArmColor = o.skin
		model = Players:CreateHumanoidModelFromDescription(d, Enum.HumanoidRigType.R6)
	end)
	if not (ok and model) then
		model = fallbackRig(name, cf, o.skin, o.shirtColor)
	else
		model.PrimaryPart = model:FindFirstChild("HumanoidRootPart") -- defaults to Head, which sinks everyone
		model:PivotTo(cf)
	end
	model.Name = name
	local humanoid = model:FindFirstChildOfClass("Humanoid")
	if humanoid then humanoid.DisplayDistanceType = Enum.HumanoidDisplayDistanceType.None end -- no name tags
	for _, d in ipairs(model:GetDescendants()) do
		if d:IsA("BasePart") then
			d.CanCollide = false
			d.Anchored = d.Name == "HumanoidRootPart"
		end
	end
	local head = model:FindFirstChild("Head")
	local decal = head and head:FindFirstChildOfClass("Decal")
	if decal then
		for _, e in ipairs(EXPRESSIONS) do
			head:SetAttribute("face_" .. e, FACE_TEX[e] or decal.Texture)
		end
	end
	model.Parent = cast
	return model
end

spawn("Noah", V(0, 2.9, -19), V(0, 0, 1), { hair = HAIR.noah, shirt = SHIRT.noah, skin = SKIN[2], shirtColor = C3(60, 110, 200) })
spawn("Zara", V(-14, 3, 44), V(0, 0, -1), { hair = HAIR.zara, shirt = SHIRT.zara, skin = SKIN[1], shirtColor = C3(40, 170, 160) })
spawn("Tyler", V(-7.5, 4, -27), V(0, 0, 1), { hair = HAIR.tyler, shirt = SHIRT.tyler, skin = SKIN[4], shirtColor = C3(30, 30, 40) })
spawn("Principal", V(12, 3, -10), V(1, 0, 0), { hair = HAIR.principal, shirt = SHIRT.principal, skin = SKIN[5], shirtColor = C3(40, 45, 80) })

-- Crowd: 3 tiers x 8 seats; the front tier's third seat is Tyler.
local SEAT_X = { -17.5, -12.5, -7.5, -2.5, 2.5, 7.5, 12.5, 17.5 }
local fanNo = 0
for r, t in ipairs(TIERS) do
	for c, x in ipairs(SEAT_X) do
		if not (r == 1 and c == 3) then
			fanNo = fanNo + 1
			local n = fanNo
			spawn(string.format("Fan%02d", n), V(x, t.top + 3, t.z), V(0, 0, 1), {
				hair = FAN_HAIR[(n - 1) % #FAN_HAIR + 1],
				shirt = FAN_SHIRT[(n - 1) % #FAN_SHIRT + 1],
				skin = SKIN[(n - 1) % #SKIN + 1],
				shirtColor = C3(60 + (n * 37) % 150, 80 + (n * 53) % 150, 120 + (n * 29) % 120),
			})
		end
	end
end

RS:SetAttribute("StoryReady", true)
