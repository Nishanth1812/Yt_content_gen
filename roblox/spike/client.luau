-- Local player only: one clock drives camera, captions, acting and screens.
-- Every frame is rebuilt from story time alone, so it can be played at any speed.
local Players = game:GetService("Players")
local RS = game:GetService("ReplicatedStorage")
local RunService = game:GetService("RunService")
local StarterGui = game:GetService("StarterGui")

local TIME_SCALE = 1 --[[TIME_SCALE]] -- record.py slows the story so no frame is missed
local LEAD = 5 -- seconds before the story; a magenta calibration card when recording
local FPS = 30
local TIMING_JSON = [==[__TIMING__]==] -- build.py fills this from timing.json
local V = Vector3.new
local HALF_PI = math.pi / 2
local player = Players.LocalPlayer
local cam = workspace.CurrentCamera

while not RS:GetAttribute("StoryReady") do
	task.wait()
end
local TIMING = game:GetService("HttpService"):JSONDecode(TIMING_JSON)
local gym = workspace:WaitForChild("Gym")
local cast = workspace:WaitForChild("Cast")
local screens = gym:WaitForChild("Screens")

-- ---------- Rigs ----------
local JOINTS = { rs = "Right Shoulder", ls = "Left Shoulder", rh = "Right Hip", lh = "Left Hip", nk = "Neck" }
local everyone = {}

local function rig(name)
	local model = cast:WaitForChild(name)
	local root = model:WaitForChild("HumanoidRootPart")
	local torso = model:WaitForChild("Torso")
	local r = { root = root, home = root.CFrame, joints = {}, head = model:WaitForChild("Head") }
	for key, jointName in pairs(JOINTS) do
		local m = torso:FindFirstChild(jointName)
		if m then
			r.joints[key] = { m = m, c0 = m.C0 }
		end
	end
	local board = Instance.new("BillboardGui")
	board.Size = UDim2.fromScale(1.4, 1.4)
	board.StudsOffset = V(0, 1.6, 0)
	board.AlwaysOnTop = true
	board.LightInfluence = 0
	local label = Instance.new("TextLabel")
	label.Size = UDim2.fromScale(1, 1)
	label.BackgroundTransparency = 1
	label.TextScaled = true
	label.Text = ""
	label.Parent = board
	board.Parent = r.head
	r.emote = label
	table.insert(everyone, r)
	return r
end

local noah, zara, tyler, principal = rig("Noah"), rig("Zara"), rig("Tyler"), rig("Principal")
local fans = {}
for i = 1, 23 do
	fans[i] = rig(string.format("Fan%02d", i))
end

-- R6 joints have rotated frames, so angles are applied in torso axes about the joint.
local function pose(r, p)
	for key, j in pairs(r.joints) do
		local a = p[key]
		j.m.C0 = a and CFrame.new(j.c0.Position) * CFrame.Angles(a.X, a.Y, a.Z) * j.c0.Rotation or j.c0
	end
end

local function place(r, at, lookAt)
	r.root.CFrame = CFrame.lookAt(at, V(lookAt.X, at.Y, lookAt.Z))
end

local function yawTo(r, target)
	local l = r.root.CFrame:PointToObjectSpace(target)
	return math.atan2(-l.X, -l.Z)
end

local function gait(phase, amp)
	local a = math.sin(phase) * (amp or 0.8)
	return { rs = V(a, 0, 0), ls = V(-a, 0, 0), rh = V(-a, 0, 0), lh = V(a, 0, 0) }
end

local function sit(extra)
	local p = { rh = V(HALF_PI, 0, 0), lh = V(HALF_PI, 0, 0) }
	for k, v in pairs(extra or {}) do
		p[k] = v
	end
	return p
end

local function ease(u)
	u = math.clamp(u, 0, 1)
	return u * u * (3 - 2 * u)
end

local function mix(a, b, u)
	return a:Lerp(b, math.clamp(u, 0, 1))
end

-- ---------- Places ----------
local NOAH_SEAT, ZARA_SEAT = V(0, 2.9, -19), V(3.2, 2.9, -19)
local NOAH_HEAD, ZARA_HEAD = V(0, 4.5, -19), V(3.2, 4.5, -19)
local TYLER_SEAT = V(-7.5, 4, -27)
local SCORE = V(0, 16.5, -22)
local SCORE_LOW = V(0, 13.5, -22) -- aim under the board so the caption clears the number

-- ---------- Screens ----------
local DARK, RED, GOLD = Color3.fromRGB(12, 12, 16), Color3.fromRGB(200, 30, 40), Color3.fromRGB(225, 40, 110)

local function setScreen(name, text, bg)
	for _, p in ipairs(screens:GetChildren()) do
		if name == "*" or p.Name == name then
			for _, g in ipairs(p:GetChildren()) do
				if g:IsA("SurfaceGui") then
					g.BG.BackgroundColor3 = bg or DARK
					g.Value.Text = text
				end
			end
		end
	end
end

local function love(n, name)
	if name then
		return "\u{2665} " .. n .. "\n" .. name
	end
	return "\u{2665}\n" .. n
end

local function score(n, bg)
	setScreen("Scoreboard", love(n), bg)
end

local monitorFx = {}
for _, d in ipairs(screens:WaitForChild("LibraryMonitor"):GetChildren()) do
	if d:IsA("Smoke") or d:IsA("Sparkles") then
		table.insert(monitorFx, d)
	end
end

-- ---------- Shots ----------
-- Same order as SHOTS in voice.py. view(c) returns camera position and target; act(c) does the rest.
-- c.u is 0..1 through the shot, c.s is story seconds, c.said(word) is true once that word is spoken.
local SHOTS = {}
local function shot(view, act, shake)
	table.insert(SHOTS, { view = view, act = act, shake = shake })
end

local function bench(noahPose, zaraPose)
	place(noah, NOAH_SEAT, V(0, 0, 0))
	pose(noah, sit(noahPose))
	place(zara, ZARA_SEAT, V(3.2, 0, 0))
	pose(zara, sit(zaraPose))
end

local function boardView()
	return V(0, 9, 3), V(0, 13.5, -22)
end

-- 1: the hook. The number is already high and climbing in frame 0.
shot(function(c)
	return mix(V(0, 4.6, -3), V(0, 4.8, -6), c.u), V(0, 11, -21)
end, function(c)
	score(c.said("hundred,") and 85 or math.floor(79 + 5 * c.u), c.said("love.") and RED or DARK)
	pose(noah, sit({ rs = V(0, 0, 2.7), ls = V(0, 0, -2.7), nk = V(0, 0.12 * math.sin(c.s * 14), 0) }))
	noah.emote.Text = "😳"
	for _, f in ipairs(fans) do
		pose(f, { nk = V(0, yawTo(f, NOAH_HEAD), 0) })
	end
end)

-- 2: It's on eighty-five.
shot(function(c)
	return mix(V(0, 12, -5), V(0, 13, -9), c.u), SCORE_LOW
end, function(c)
	local beat = math.floor(c.s * 6) % 2 == 0
	score(85, (c.said("eighty-five.") and beat) and RED or DARK)
end)

-- 3: the rule
shot(function(c)
	return mix(V(4, 0.9, -6), V(1, 1.4, -7), c.u), SCORE
end, function(c)
	score(math.floor(ease(c.u / 0.85) * 85))
	pose(noah, sit())
end)

-- 4: it shows their name
shot(function(c)
	return mix(V(0, 9, 4), V(0, 10, 0), c.u), V(0, 14.5, -22)
end, function(c)
	if c.said("name.") then
		setScreen("Scoreboard", love(100, "???"), GOLD)
	else
		score(c.said("hundred,") and 100 or 92, c.said("hundred,") and RED or DARK)
	end
end)

-- 5: the principal and the donut
shot(function(c)
	if c.said("Her") then
		return mix(V(41, 6, -13), V(41.5, 5.8, -15), c.u), V(42, 5.2, -25.4)
	end
	return mix(V(32, 6.5, -15), V(31.5, 6.2, -14.8), c.u), V(23, 3.6, -12.2)
end, function(c)
	local at = mix(V(19, 3, -11), V(23, 3, -12), ease(c.u / 0.45))
	place(principal, at, V(26, 3, -14))
	pose(principal, c.u < 0.45 and gait(c.s * 9) or { rs = V(1.3, 0, 0), ls = V(1.3, 0, 0) })
	principal.emote.Text = c.said("hundred") and "😍" or ""
	if c.said("Her") then
		setScreen("LibraryMonitor", love(100, "DONUT"), GOLD)
		for _, fx in ipairs(monitorFx) do
			fx.Enabled = true
		end
	end
end)

-- 6: I'm Noah
shot(function(c)
	local up = ease((c.u - 0.55) / 0.35)
	return mix(V(1.2, 5.2, -12), V(0, 5, -4), up), mix(NOAH_HEAD, V(0, 12, -21), up)
end, function(c)
	score(85)
	pose(noah, sit({ rs = V(0, 0, 2.4 + 0.4 * math.sin(c.s * 10)) }))
end)

-- 7: never looked at her
shot(function(c)
	return mix(V(0.9, 5, -13), V(0.6, 4.9, -14.2), c.u), NOAH_HEAD
end, function(c)
	score(85)
	pose(noah, sit({ nk = V(0, -0.9, 0) }))
	noah.emote.Text = c.said("Not") and "🙈" or ""
end)

-- 8: she sits down next to him
shot(function(c)
	return mix(V(1.6, 5.4, -5), V(1.6, 5, -8), c.u), V(1.6, 4.3, -19)
end, function(c)
	score(c.said("next") and 89 or 85)
	local walk = ease(c.u / 0.6)
	if walk < 1 then
		place(zara, mix(V(7, 3, -15), V(3.2, 3, -18), walk), V(1, 3, -19))
		pose(zara, gait(c.s * 9))
		pose(noah, sit())
	else
		bench({ nk = V(0.15, 0, 0) })
		noah.emote.Text = "😨"
	end
end)

-- 9, 10: the number first, then what he thinks about
local function distraction(n, cue, emoji)
	shot(function(c)
		if c.said(cue) then
			return mix(V(-0.6, 5, -13), V(-0.4, 4.9, -14), c.u), NOAH_HEAD
		end
		return V(0, 12, -5), SCORE_LOW
	end, function(c)
		score(n, RED)
		bench({ nk = V(0.35, -0.7, 0) })
		noah.emote.Text = c.said(cue) and emoji or ""
	end)
end
distraction(90, "I", "💸")
distraction(94, "Wet", "🧦")

-- 11: she is only tying her shoe
shot(function(c)
	if c.said("Bro,") then
		return mix(V(1.6, 5.4, -9), V(1.6, 5.2, -10), c.u), V(1.6, 4, -19)
	end
	return V(0, 12, -5), SCORE_LOW
end, function(c)
	score(97, RED)
	bench({ nk = V(0.2, -0.6, 0) }, { rs = V(0.9, 0, 0), ls = V(0.9, 0, 0), nk = V(-0.5, 0, 0) })
	zara.root.CFrame = zara.root.CFrame * CFrame.new(0, -0.5, -0.4) * CFrame.Angles(-0.55, 0, 0)
	noah.emote.Text = c.said("Bro,") and "😱" or ""
end)

-- 12: Tyler notices and the whole school turns
shot(function(c)
	if c.said("Look,") then
		return mix(V(0, 10, 3), V(0, 8, -2), c.u), V(0, 6, -27)
	end
	return mix(V(-5, 6, -15), V(-6, 6, -18), c.u), V(-7.5, 5.5, -27)
end, function(c)
	score(97)
	bench()
	place(tyler, TYLER_SEAT, NOAH_HEAD)
	pose(tyler, { rs = V(1.5, 0, 0), nk = V(0, yawTo(tyler, NOAH_HEAD), 0) })
	tyler.emote.Text = "❗"
	if c.said("Look,") then
		for i, f in ipairs(fans) do
			pose(f, { nk = V(0, yawTo(f, NOAH_HEAD), 0) })
			f.emote.Text = i % 3 == 0 and "👀" or ""
		end
	end
end)

-- 13: end of part 1
shot(function(c)
	return mix(V(0, 12, -5), V(0, 13, -9), c.u), SCORE_LOW
end, function(c)
	score(97, math.floor(c.s * 6) % 2 == 0 and RED or DARK)
	bench()
end)

-- 14: part 2 opens cold, so it restates the stakes
shot(function(c)
	return mix(V(0, 4.6, -3), V(0, 4.8, -6), c.u), V(0, 11, -21)
end, function(c)
	score(97, RED)
	bench({ rs = V(0, 0, 2.7), ls = V(0, 0, -2.7), nk = V(0, 0.12 * math.sin(c.s * 14), 0) }, { nk = V(0, -0.6, 0) })
	noah.emote.Text = "😳"
	for i, f in ipairs(fans) do
		pose(f, { nk = V(0, yawTo(f, NOAH_HEAD), 0) })
		f.emote.Text = i % 3 == 0 and "👀" or ""
	end
end)

-- 15: Tyler shows off
shot(function(c)
	return mix(V(-8, 1.8, -16), V(-7.8, 2.4, -17), c.u), mix(V(-7.5, 5.2, -27), V(-7.5, 6, -27), c.u)
end, function(c)
	place(tyler, TYLER_SEAT, V(-7.5, 4, 0))
	local flex = c.said("He") and 1 or 0
	pose(tyler, { rs = V(0, 0, 2.4 * flex), ls = V(0, 0, -2.4 * flex), nk = V(0, 0, c.said("winked.") and 0.3 or 0) })
	tyler.emote.Text = c.said("winked.") and "😉" or "😎"
end)

-- 14: the screen says three, then names who he loves
shot(function(c)
	if c.said("Tyler.") then
		return V(-5.5, 6, -18), V(-7.5, 5.6, -27)
	end
	return boardView()
end, function(c)
	place(tyler, TYLER_SEAT, V(-7.5, 4, 0))
	if c.said("hundred,") then
		setScreen("Scoreboard", love(100, "TYLER"), GOLD)
		pose(tyler, { rs = V(2.8, 0, 0.2), ls = V(0, 0, -2.8), nk = V(-0.2, 0, 0) })
		tyler.emote.Text = "😳"
	else
		score(3)
	end
end)

-- 15: He ran.
shot(function(c)
	return V(-4, 5, -6), mix(V(-7.5, 5, -27), V(-22, 4, -12), ease(c.u))
end, function(c)
	setScreen("Scoreboard", love(100, "TYLER"), GOLD)
	place(tyler, mix(V(-7.5, 4, -27), V(-26, 3, -8), ease(c.u)), V(-30, 3, -4))
	pose(tyler, gait(c.s * 18, 1.2))
	tyler.emote.Text = "💨"
end)

-- 16: ninety-eight, ninety-nine
shot(function(c)
	if c.said("Ninety-nine.") then
		return mix(V(1.6, 5.4, -7), V(1.6, 5.2, -9), c.u), V(1.6, 4.4, -19)
	end
	return V(0, 12, -5), SCORE_LOW
end, function(c)
	score(c.said("Ninety-nine.") and 99 or 98, RED)
	bench({ nk = V(0, -0.5, 0) }, { nk = V(0, -0.7, 0.2) })
	noah.emote.Text = c.said("Ninety-nine.") and "😖" or ""
end)

-- 17: why won't you look at me
shot(function(c)
	return mix(V(1.4, 5, -14.5), V(1.9, 4.9, -15.3), c.u), ZARA_HEAD
end, function(c)
	score(99, RED)
	bench(nil, { nk = V(0.05 * math.sin(c.s * 5), -0.6, 0.18) })
	zara.emote.Text = "🥺"
end)

-- 18: so I did
shot(function(c)
	return mix(V(1.6, 4.9, -14), V(1, 4.8, -15.2), c.u), NOAH_HEAD
end, function(c)
	score(99, RED)
	local turn = ease((c.u - 0.25) / 0.4)
	bench({ nk = V(0, -0.8 + 1.6 * turn, 0) }, { nk = V(0, -0.6, 0.1) })
	noah.emote.Text = turn >= 1 and "❤️" or ""
end)

-- 19: the scoreboard breaks
shot(boardView, function(c)
	setScreen("Scoreboard", "ERROR", math.floor(c.s * 9) % 2 == 0 and RED or DARK)
	bench()
end, true)

-- 20: then every other screen
shot(function(c)
	if c.ones == 1 then
		return V(-35, 16, -25), V(-35, 14, -39.4)
	elseif c.ones == 2 then
		return V(41, 6, -14), V(42, 5.3, -25.4)
	elseif c.ones == 3 then
		return V(-13, 9.5, -28), V(-24.2, 7.5, -28)
	end
	return mix(V(0, 12, 6), V(0, 14, 24), c.u), V(0, 11, -28)
end, function(c)
	setScreen("Scoreboard", "ERROR", RED)
	if c.said("Then") then
		for _, name in ipairs({ "WallBack1", "WallBack2", "LibraryMonitor", "PoleScreen" }) do
			setScreen(name, love(100), GOLD)
		end
	end
	bench()
end)

-- 21: I didn't do that
shot(function(c)
	return mix(V(0.6, 4.8, -14), V(0.4, 4.7, -15.2), c.u), NOAH_HEAD
end, function(c)
	setScreen("*", love(100), GOLD)
	bench({ rs = V(0, 0, 2.6), ls = V(0, 0, -2.6), nk = V(-0.15, 0.1 * math.sin(c.s * 12), 0) })
	noah.emote.Text = "😨"
end)

-- 22: the payoff, with both of them under the board
shot(function(c)
	return mix(V(0.6, 5, -1), V(0.4, 5.2, -4), c.u), V(0.2, 10.5, -21)
end, function(c)
	if c.said("mine.") then
		setScreen("*", love(100, "NOAH"), GOLD)
		bench({ nk = V(-0.2, 0.6, 0) }, { nk = V(0, -0.7, 0.15) })
		noah.emote.Text, zara.emote.Text = "😳", "❤️"
	else
		setScreen("*", love(100), GOLD)
		bench({}, { nk = V(0, -0.5, 0) })
	end
end)

-- 23: button
shot(function(c)
	return mix(V(40.5, 5.8, -7), V(40.5, 5.6, -9), c.u), V(40.5, 4.8, -24)
end, function(c)
	setScreen("LibraryMonitor", love(100, "TYLER"), GOLD)
	place(tyler, V(37.8, 3, -21), V(40.5, 3, 0))
	pose(tyler, { rs = V(0, 0, 2.4), ls = V(0, 0, -2.4), nk = V(0, 0, 0.2 * math.sin(c.s * 4)) })
	tyler.emote.Text = "😍"
end)

-- ---------- Timeline ----------
assert(#SHOTS == #TIMING, "client.luau and voice.py have different shot counts")
local STORY_END = 0
for i, sh in ipairs(SHOTS) do
	sh.start, sh.dur, sh.speech, sh.words = STORY_END, TIMING[i].dur, TIMING[i].speech, TIMING[i].words
	STORY_END = STORY_END + sh.dur
end

-- ---------- Layout (9:16 window, black bars, caption, frame counter) ----------
local gui = Instance.new("ScreenGui")
gui.Name = "Story"
gui.IgnoreGuiInset = true
gui.ResetOnSpawn = false
gui.DisplayOrder = 50
gui.Parent = player:WaitForChild("PlayerGui")

local function panel(z, color)
	local f = Instance.new("Frame")
	f.BackgroundColor3 = color
	f.BorderSizePixel = 0
	f.ZIndex = z
	f.Parent = gui
	return f
end
local BLACK = Color3.new(0, 0, 0)
local barL, barR, barT, barB = panel(2, BLACK), panel(2, BLACK), panel(2, BLACK), panel(2, BLACK)
local card = panel(10, BLACK)
local bits = {}
for i = 1, 12 do
	bits[i] = panel(11, BLACK)
end

local caption = Instance.new("TextLabel")
caption.AnchorPoint = Vector2.new(0.5, 0.5)
caption.BackgroundTransparency = 1
caption.Font = Enum.Font.GothamBlack
caption.TextScaled = true
caption.TextColor3 = Color3.new(1, 1, 1)
caption.ZIndex = 5
caption.Parent = gui
local stroke = Instance.new("UIStroke")
stroke.Thickness = 5
stroke.Parent = caption

cam.FieldOfView = 60 -- vertical; the framing in every shot assumes this

local function layout(vs)
	local vw, vh = vs.X, vs.Y
	local ww, wh = math.floor(vh * 9 / 16), vh
	if ww > vw then
		ww, wh = vw, math.floor(vw * 16 / 9)
	end
	local x0, y0 = math.floor((vw - ww) / 2), math.floor((vh - wh) / 2)
	barL.Position, barL.Size = UDim2.fromOffset(0, 0), UDim2.fromOffset(x0, vh)
	barR.Position, barR.Size = UDim2.fromOffset(x0 + ww, 0), UDim2.fromOffset(vw - x0 - ww, vh)
	barT.Position, barT.Size = UDim2.fromOffset(0, 0), UDim2.fromOffset(vw, y0)
	barB.Position, barB.Size = UDim2.fromOffset(0, y0 + wh), UDim2.fromOffset(vw, vh - y0 - wh)
	card.Position, card.Size = UDim2.fromOffset(x0, y0), UDim2.fromOffset(ww, wh)
	caption.Position = UDim2.fromOffset(x0 + ww / 2, y0 + wh * 0.66)
	caption.Size = UDim2.fromOffset(ww * 0.9, wh * 0.085)
	-- record.py finds these from the calibration card: keep the two formulas in step
	for i, b in ipairs(bits) do
		b.Position = UDim2.fromOffset(x0 - i * ww * 0.035, y0 + wh - ww * 0.035)
		b.Size = UDim2.fromOffset(ww * 0.025, ww * 0.025)
	end
end

local function setBits(n)
	for i, b in ipairs(bits) do
		b.Visible = n ~= nil
		if n then
			b.BackgroundColor3 = bit32.band(n, bit32.lshift(1, i - 1)) ~= 0 and Color3.new(1, 1, 1)
				or Color3.fromRGB(60, 60, 60)
		end
	end
end

-- ---------- Frame update ----------
local function draw(s)
	local idx = 1
	for i, sh in ipairs(SHOTS) do
		if s >= sh.start then
			idx = i
		end
	end
	local sh = SHOTS[idx]
	local el = s - sh.start

	for _, r in ipairs(everyone) do
		r.root.CFrame = r.home
		pose(r, {})
		r.emote.Text = ""
	end
	for _, fx in ipairs(monitorFx) do
		fx.Enabled = false
	end
	setScreen("*", "\u{2665}")

	local c = { u = math.clamp(el / sh.dur, 0, 1), s = s, ones = 0 }
	function c.said(word)
		for _, w in ipairs(sh.words) do
			if w[2] == word then
				return el >= w[1]
			end
		end
		error("shot " .. idx .. " never says " .. word)
	end

	local text = ""
	for _, w in ipairs(sh.words) do
		if el >= w[1] then
			text = w[2]
			if w[2] == "One" then
				c.ones = c.ones + 1
			end
		end
	end
	caption.Text = el <= sh.speech + 0.1 and text or ""

	sh.act(c)
	local from, to = sh.view(c)
	local shake = sh.shake and V(math.sin(s * 53) * 0.15, math.sin(s * 41) * 0.15, 0) or V(0, 0, 0)
	cam.CFrame = CFrame.lookAt(from + shake, to)
end

local clock, lastSize = 0, nil
RunService.RenderStepped:Connect(function(dt)
	cam.CameraType = Enum.CameraType.Scriptable
	if cam.ViewportSize ~= lastSize then
		lastSize = cam.ViewportSize
		layout(lastSize)
	end
	clock = clock + dt
	local recording = TIME_SCALE < 1
	if clock < LEAD then
		draw(0)
		card.Visible = recording
		card.BackgroundColor3 = Color3.fromRGB(255, 0, 255)
		if not recording then
			caption.Text = tostring(math.ceil(LEAD - clock))
		end
		setBits(nil)
		return
	end
	local s = (clock - LEAD) * TIME_SCALE
	if s >= STORY_END then
		card.Visible = true
		card.BackgroundColor3 = BLACK
		caption.Text = ""
		setBits(recording and 4095 or nil)
		return
	end
	card.Visible = false
	draw(s)
	setBits(recording and math.floor(s * FPS) or nil)
end)

pcall(function()
	StarterGui:SetCoreGuiEnabled(Enum.CoreGuiType.All, false)
end)
game:GetService("UserInputService").MouseIconEnabled = false
