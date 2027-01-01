# Copyright 2026 Mifsopo. All Rights Reserved.
"""Fixed scripts that prove the members only a Luau function can reach: callbacks, functions that take one, and what a
registered test hands back. A typed call cannot pass a function, so these scripts are written into MifBridge's scratch
folder for one play test, each uses its members and leaves one StringValue per member, a typed read in the running game
takes those values, and the scripts are removed.

A value is "<token> ok <what was seen>" or "<token> no <why>". The token is this run's own, so a value left by another run
proves nothing. Every value starts as "no: not reached", so a member whose code never ran is said, not missing.
A member counts as play-fixture, and only when a value of this run says ok in a trusted reply (domain_release.HOWS).
"""
import json

FOLDER = "MifFixtures"
SERVER_OUT, CLIENT_OUT = "MifFixtureServer", "MifFixtureClient"        # under ReplicatedStorage in the running game
PART, GUI = "MifFixtureDrag", "MifFixtureGui"
HOW = "play-fixture"

_CASE = ["Assert", "AssertLegacy", "Check", "Require", "RequireLegacy", "Message", "EndTest", "GetTestTags", "SuiteName",
         "TestId", "TestName", "TimeoutSec"]
_RESULT = ["Duration", "FailedChecks", "PassedChecks", "SkipReason", "Status", "SuiteName", "TestId", "TestName",
           "UncaughtError", "GetFailures", "GetTestTags"]
_FAILURE = ["GetActual", "GetExpected", "GetSource", "Line", "Matcher", "Message", "StackTrace"]
_SUITE = ["GetTestTags", "RegisterTest", "SuiteName", "TimeoutSec"]
SERVER_ROWS = (["RunService.BindToSimulation", "RunService.BindToSimulationParallel", "RunService.BindToAnimation",
                "RunService.BindToAnimationParallel", "BindableFunction.OnInvoke", "BindableFunction.Invoke",
                "RemoteFunction.OnServerInvoke", "RemoteFunction.InvokeClient", "Actor.BindToMessage",
                "Actor.BindToMessageParallel", "Actor.SendMessage", "ScriptContext.Error",
                "TextChannel.ShouldDeliverCallback", "DragDetector.AddConstraintFunction",
                "DragDetector.SetDragStyleFunction", "DragDetector.SetPermissionPolicyFunction",
                "TestService.RegisterSuite", "TestService.RegisterTest", "TestService.ListTests",
                "TestExecutionContext.Skip"]
               + ["TestCase." + n for n in _CASE] + ["TestResult." + n for n in _RESULT]
               + ["TestFailure." + n for n in _FAILURE] + ["TestSuite." + n for n in _SUITE])
CLIENT_ROWS = ["RunService.BindToRenderStep", "RunService.UnbindFromRenderStep", "RunService.BindToSimulation",
               "RunService.BindToAnimation", "RemoteFunction.InvokeServer", "RemoteFunction.OnClientInvoke",
               "TextChatService.OnBubbleAdded", "TextChatService.OnChatWindowAdded", "TextChatService.OnIncomingMessage",
               "TextChannel.OnIncomingMessage", "DragDetector.AddConstraintFunction", "DragDetector.SetDragStyleFunction",
               "DragDetector.SetPermissionPolicyFunction", "UIDragDetector.AddConstraintFunction",
               "UIDragDetector.SetDragStyleFunction", "ContextActionService.BindAction",
               "ContextActionService.BindActionAtPriority", "Chat.RegisterChatCallback", "Chat.InvokeChatCallback"]
MEMBERS = sorted(set(SERVER_ROWS) | set(CLIENT_ROWS))

_HEAD = r'''-- MifBridge callback fixture: a fixed script written for one play test and removed after it.
if not game:GetService("RunService"):IsStudio() then return end -- left in a saved place, it does nothing live
local HttpService = game:GetService("HttpService")
local Replicated = game:GetService("ReplicatedStorage")
local RunService = game:GetService("RunService")
local top = workspace:WaitForChild("MifScratch"):WaitForChild("MifFixtures")
local token = top:GetAttribute("Token")
local out = Instance.new("Folder")
out.Name = OUT_NAME
for _, member in ipairs(HttpService:JSONDecode(top:GetAttribute(ROWS_NAME))) do
	local v = Instance.new("StringValue")
	v.Name = string.gsub(member, "%.", "_")
	v.Value = token .. " no not reached"
	v.Parent = out
end
out.Parent = Replicated
-- The first ok stays: a later try never turns a proof back into a failure.
local function say(member, ok, detail)
	local v = out:FindFirstChild((string.gsub(member, "%.", "_")))
	if v == nil then error("no row for " .. member, 0) end
	if string.sub(v.Value, #token + 2, #token + 3) == "ok" then return end
	v.Value = token .. (if ok then " ok " else " no ") .. string.sub(tostring(detail), 1, 300)
end
-- Run one group; its error is the answer of every member it names that has none of its own.
local function group(members, fn)
	task.spawn(function()
		local ok, err = xpcall(fn, function(e) return tostring(e) end)
		if ok then return end
		for _, m in ipairs(members) do
			local v = out:FindFirstChild((string.gsub(m, "%.", "_")))
			if v and v.Value == token .. " no not reached" then say(m, false, err) end
		end
	end)
end
-- A function bound to a step must run on its own, and stop once it is let go.
local function step(member, bind)
	group({ member }, function()
		local n = 0
		local conn = bind(function() n += 1 end)
		task.wait(1.5)
		conn:Disconnect()
		say(member, n > 0, n .. " calls in 1.5 s")
	end)
end
local function dragged(detector, inDragSpace)
	local constrained, styled, allowed = 0, 0, 0
	group({ "DragDetector.AddConstraintFunction" }, function()
		detector:AddConstraintFunction(1, function(motion)
			constrained += 1
			say("DragDetector.AddConstraintFunction", typeof(motion) == "CFrame", constrained .. " calls, given a "
				.. typeof(motion))
			return motion
		end)
	end)
	group({ "DragDetector.SetDragStyleFunction" }, function()
		detector:SetDragStyleFunction(function(ray)
			styled += 1
			say("DragDetector.SetDragStyleFunction", typeof(ray) == "Ray", styled .. " calls, given a " .. typeof(ray))
			return inDragSpace
		end)
	end)
	group({ "DragDetector.SetPermissionPolicyFunction" }, function()
		detector:SetPermissionPolicyFunction(function(player)
			allowed += 1
			say("DragDetector.SetPermissionPolicyFunction", typeof(player) == "Instance" and player:IsA("Player"),
				allowed .. " calls, given " .. tostring(player))
			return true
		end)
	end)
end
'''

SERVER = _HEAD.replace("OUT_NAME", '"%s"' % SERVER_OUT).replace("ROWS_NAME", '"ServerRows"') + r'''
local Players = game:GetService("Players")
step("RunService.BindToSimulation", function(fn) return RunService:BindToSimulation(fn) end)
step("RunService.BindToAnimation", function(fn) return RunService:BindToAnimation(fn) end)

group({ "BindableFunction.OnInvoke", "BindableFunction.Invoke" }, function()
	local b = Instance.new("BindableFunction")
	local given = nil
	b.OnInvoke = function(x, y)
		given = { x, y }
		return x + y, "from OnInvoke"
	end
	local sum, word = b:Invoke(20, 22)
	say("BindableFunction.OnInvoke", given ~= nil and given[1] == 20 and given[2] == 22, "called with 20 and 22")
	say("BindableFunction.Invoke", sum == 42 and word == "from OnInvoke", tostring(sum) .. ", " .. tostring(word))
	b:Destroy()
end)

local remote = Instance.new("RemoteFunction")
remote.Name = "MifFixtureRemote"
remote.OnServerInvoke = function(player, word)
	say("RemoteFunction.OnServerInvoke", typeof(player) == "Instance" and player:IsA("Player") and word == "ping",
		"called by " .. tostring(player) .. " with " .. tostring(word))
	return "pong"
end
remote.Parent = Replicated
group({ "RemoteFunction.InvokeClient" }, function()
	local player = Players:GetPlayers()[1] or Players.PlayerAdded:Wait()
	local answer = remote:InvokeClient(player, 21)
	say("RemoteFunction.InvokeClient", answer == 42, "21 came back as " .. tostring(answer))
end)

group({ "Actor.SendMessage", "Actor.BindToMessage", "Actor.BindToMessageParallel" }, function()
	local actor = top:WaitForChild("Worker", 10)
	local t = os.clock()
	while actor:GetAttribute("Bound") ~= true and os.clock() - t < 10 do task.wait(0.1) end
	if actor:GetAttribute("Bound") ~= true then
		error("the actor did not bind: " .. tostring(actor:GetAttribute("Failed")), 0)
	end
	actor:SendMessage("MifSerial", 41)
	actor:SendMessage("MifParallel", 43)
	task.wait(1.5)
	local a, b = actor:GetAttribute("Serial"), actor:GetAttribute("Parallel")
	say("Actor.BindToMessage", a == 41, "heard " .. tostring(a))
	say("Actor.BindToMessageParallel", b == 43, "heard " .. tostring(b))
	say("Actor.SendMessage", a == 41 or b == 43, "41 arrived as " .. tostring(a) .. ", 43 as " .. tostring(b))
end)
for _, name in ipairs({ "BindToSimulationParallel", "BindToAnimationParallel" }) do
	group({ "RunService." .. name }, function()
		local actor = top:WaitForChild("Worker", 10)
		local t = os.clock()
		while actor:GetAttribute(name) == nil and os.clock() - t < 10 do task.wait(0.1) end
		local n = actor:GetAttribute(name)
		say("RunService." .. name, type(n) == "number" and n > 0, tostring(n) .. " (calls in 1.5 s, or why not)")
	end)
end

group({ "ScriptContext.Error" }, function()
	local seen = nil
	local conn = game:GetService("ScriptContext").Error:Connect(function(message, trace, source)
		if string.find(message, "mif fixture planted error", 1, true) then seen = { message, trace, source } end
	end)
	task.spawn(function() error("mif fixture planted error") end)
	task.wait(1)
	conn:Disconnect()
	say("ScriptContext.Error", seen ~= nil and seen[3] == script, if seen then seen[1] else "it did not fire")
end)

group({ "TextChannel.ShouldDeliverCallback" }, function()
	local general = game:GetService("TextChatService"):WaitForChild("TextChannels", 20):WaitForChild("RBXGeneral", 20)
	general.ShouldDeliverCallback = function(message, source)
		say("TextChannel.ShouldDeliverCallback", typeof(message) == "Instance" and typeof(source) == "Instance",
			"asked about " .. tostring(message) .. " for " .. tostring(source))
		return true
	end
end)

group({ "DragDetector.AddConstraintFunction", "DragDetector.SetDragStyleFunction",
	"DragDetector.SetPermissionPolicyFunction" }, function()
	local player = Players:GetPlayers()[1] or Players.PlayerAdded:Wait()
	local character = player.Character or player.CharacterAdded:Wait()
	local root = character:WaitForChild("HumanoidRootPart", 20)
	task.wait(3) -- the character lands and the client's camera settles behind it
	local part = Instance.new("Part")
	part.Name, part.Anchored, part.CanCollide, part.Size = "MifFixtureDrag", true, false, Vector3.new(3, 3, 1)
	part.CFrame = root.CFrame * CFrame.new(6, 0, -10)
	local detector = Instance.new("DragDetector")
	detector.Name = "Drag"
	detector.DragStyle = Enum.DragDetectorDragStyle.Scriptable
	detector.PermissionPolicy = Enum.DragDetectorPermissionPolicy.Scriptable
	detector.Parent = part
	dragged(detector, part.CFrame)
	part.Parent = workspace
end)

local suiteRows = {}
for _, v in ipairs(out:GetChildren()) do
	if string.sub(v.Name, 1, 4) == "Test" then
		table.insert(suiteRows, (string.gsub(v.Name, "_", ".")))
	end
end
group(suiteRows, function()
	local Tests = game:GetService("TestService")
	local cases, atRun = {}, {}
	local suite = Tests:RegisterSuite("MifFixtureSuite", { Tags = { "mifsuite" }, TimeoutSec = 20 })
	say("TestService.RegisterSuite", suite:IsA("TestSuite"), suite.ClassName)
	say("TestSuite.SuiteName", suite.SuiteName == "MifFixtureSuite", suite.SuiteName)
	say("TestSuite.TimeoutSec", suite.TimeoutSec == 20, suite.TimeoutSec)
	say("TestSuite.GetTestTags", table.find(suite:GetTestTags(), "mifsuite") ~= nil, table.concat(suite:GetTestTags(), ","))
	local function add(name, fn)
		cases[name] = suite:RegisterTest(name, fn, { Tags = { "miftest" }, TimeoutSec = 15 })
	end
	add("Assert", function(case) case:Assert(true, "mif holds") end)
	add("AssertLegacy", function(case) case:AssertLegacy(true, "mif holds") end)
	add("Check", function(case) case:Check(7, 7, "mif equal") end)
	add("Require", function(case) case:Require(7, 7, "mif equal") end)
	add("RequireLegacy", function(case) case:RequireLegacy(true, "mif holds") end)
	add("Message", function(case)
		case:Message("mif fixture message")
		atRun.SuiteName, atRun.TestId, atRun.TestName = case.SuiteName, case.TestId, case.TestName
		atRun.TimeoutSec, atRun.Tags = case.TimeoutSec, case:GetTestTags()
	end)
	add("EndTest", function(case)
		case:EndTest("mif ends here")
		task.wait(8)
	end)
	add("Fails", function(case) case:Check(7, 8, "mif planted failure") end)
	add("Errors", function() error("mif planted test error") end)
	add("Skips", function(_case, context) context:Skip("mif planted skip") end)
	local lone = Tests:RegisterTest("MifFixtureLone", function(case) case:Assert(true, "mif holds") end)
	say("TestSuite.RegisterTest", cases.Assert ~= nil and cases.Assert:IsA("TestCase"), typeof(cases.Assert))

	local listed = Tests:ListTests()
	say("TestService.ListTests", type(listed) == "table" and #listed >= 11, #listed .. " listed")
	local heard = false
	local conn = game:GetService("LogService").MessageOut:Connect(function(message)
		heard = heard or string.find(message, "mif fixture message", 1, true) ~= nil
	end)
	local run = Tests:RunTestsAsync()
	task.wait(0.5)
	conn:Disconnect()
	local got = {}
	for _, r in ipairs(run:GetTests()) do got[r.TestName] = r end
	say("TestService.RegisterTest", lone ~= nil and got.MifFixtureLone ~= nil
		and got.MifFixtureLone.Status == Enum.TestCaseStatus.Pass, tostring(got.MifFixtureLone))
	for _, name in ipairs({ "Assert", "AssertLegacy", "Check", "Require", "RequireLegacy" }) do
		local r = got[name]
		say("TestCase." .. name, r ~= nil and r.Status == Enum.TestCaseStatus.Pass and r.PassedChecks >= 1,
			if r then r.Status.Name .. ", " .. r.PassedChecks .. " passed" else "no result")
	end
	say("TestCase.Message", heard, "the message reached the Output")
	say("TestCase.SuiteName", atRun.SuiteName == "MifFixtureSuite", atRun.SuiteName)
	say("TestCase.TestName", atRun.TestName == "Message", atRun.TestName)
	say("TestCase.TimeoutSec", atRun.TimeoutSec == 15, atRun.TimeoutSec)
	say("TestCase.GetTestTags", atRun.Tags ~= nil and table.find(atRun.Tags, "miftest") ~= nil,
		table.concat(atRun.Tags or {}, ","))
	local r = got.Message
	say("TestCase.TestId", r ~= nil and atRun.TestId ~= "" and atRun.TestId == r.TestId, atRun.TestId)
	say("TestResult.TestId", r ~= nil and r.TestId ~= "" and atRun.TestId == r.TestId, r and r.TestId)
	say("TestResult.TestName", r ~= nil and r.TestName == "Message", r and r.TestName)
	say("TestResult.SuiteName", r ~= nil and r.SuiteName == "MifFixtureSuite", r and r.SuiteName)
	say("TestResult.GetTestTags", r ~= nil and table.find(r:GetTestTags(), "miftest") ~= nil,
		table.concat(r and r:GetTestTags() or {}, ","))
	local e = got.EndTest
	say("TestCase.EndTest", e ~= nil and e.Duration < 5, "a test that would wait 8 s took " .. tostring(e and e.Duration))
	say("TestResult.Duration", e ~= nil and got.Assert ~= nil and type(e.Duration) == "number" and e.Duration >= 0,
		e and e.Duration)
	say("TestResult.PassedChecks", got.Check ~= nil and got.Check.PassedChecks == 1, got.Check and got.Check.PassedChecks)
	local f = got.Fails
	say("TestResult.Status", f ~= nil and f.Status == Enum.TestCaseStatus.Fail, f and f.Status)
	say("TestResult.FailedChecks", f ~= nil and f.FailedChecks == 1, f and f.FailedChecks)
	local failures = if f then f:GetFailures() else {}
	say("TestResult.GetFailures", #failures == 1, #failures .. " failures of the one planted")
	local x = got.Errors
	say("TestResult.UncaughtError", x ~= nil and string.find(x.UncaughtError, "mif planted test error", 1, true) ~= nil,
		x and x.UncaughtError)
	local s = got.Skips
	say("TestResult.SkipReason", s ~= nil and s.SkipReason == "mif planted skip", s and s.SkipReason)
	say("TestExecutionContext.Skip", s ~= nil and s.Status == Enum.TestCaseStatus.Skipped, s and s.Status)
	local w = failures[1]
	if w == nil then error("the planted failure gave no TestFailure", 0) end
	say("TestFailure.GetActual", w:GetActual() == 7, w:GetActual())
	say("TestFailure.GetExpected", w:GetExpected() == 8, w:GetExpected())
	say("TestFailure.Message", string.find(w.Message, "mif planted failure", 1, true) ~= nil, w.Message)
	say("TestFailure.Line", w.Line > 0, w.Line)
	say("TestFailure.Matcher", w.Matcher ~= "", w.Matcher)
	say("TestFailure.StackTrace", w.StackTrace ~= "", w.StackTrace)
	say("TestFailure.GetSource", w:GetSource() == script, w:GetSource())
end)
'''

ACTOR = r'''-- MifBridge callback fixture: the half that must run inside an Actor. Written for one play test and removed after it.
local RunService = game:GetService("RunService")
if not RunService:IsStudio() then return end
local actor = script:GetActor()
local ok, err = pcall(function()
	actor:BindToMessage("MifSerial", function(n) actor:SetAttribute("Serial", n) end)
	actor:BindToMessageParallel("MifParallel", function(n)
		task.synchronize()
		actor:SetAttribute("Parallel", n)
	end)
end)
if not ok then actor:SetAttribute("Failed", tostring(err)) end
actor:SetAttribute("Bound", ok)
for _, name in ipairs({ "BindToSimulationParallel", "BindToAnimationParallel" }) do
	task.spawn(function()
		local n = 0
		local okB, conn = pcall(function() return (RunService :: any)[name](RunService, function() n += 1 end) end)
		if not okB then
			actor:SetAttribute(name, tostring(conn))
			return
		end
		task.wait(1.5)
		conn:Disconnect()
		actor:SetAttribute(name, n)
	end)
end
'''

CLIENT = _HEAD.replace("OUT_NAME", '"%s"' % CLIENT_OUT).replace("ROWS_NAME", '"ClientRows"') + r'''
local player = game:GetService("Players").LocalPlayer
step("RunService.BindToSimulation", function(fn) return RunService:BindToSimulation(fn) end)
step("RunService.BindToAnimation", function(fn) return RunService:BindToAnimation(fn) end)
group({ "RunService.BindToRenderStep", "RunService.UnbindFromRenderStep" }, function()
	local n = 0
	RunService:BindToRenderStep("MifFixture", Enum.RenderPriority.Last.Value + 2, function() n += 1 end)
	task.wait(1)
	RunService:UnbindFromRenderStep("MifFixture")
	local atUnbind = n
	say("RunService.BindToRenderStep", n > 0, n .. " calls in 1 s")
	task.wait(1)
	say("RunService.UnbindFromRenderStep", atUnbind > 0 and n <= atUnbind + 1, (n - atUnbind) .. " calls in the 1 s after")
end)

group({ "RemoteFunction.InvokeServer", "RemoteFunction.OnClientInvoke" }, function()
	local remote = Replicated:WaitForChild("MifFixtureRemote", 20)
	remote.OnClientInvoke = function(n)
		say("RemoteFunction.OnClientInvoke", n == 21, "called with " .. tostring(n))
		return n * 2
	end
	local answer = remote:InvokeServer("ping")
	say("RemoteFunction.InvokeServer", answer == "pong", "ping came back as " .. tostring(answer))
end)

local Chat = game:GetService("TextChatService")
for _, name in ipairs({ "OnIncomingMessage", "OnBubbleAdded", "OnChatWindowAdded" }) do
	group({ "TextChatService." .. name }, function()
		(Chat :: any)[name] = function(message)
			say("TextChatService." .. name, typeof(message) == "Instance" and message:IsA("TextChatMessage"),
				"called with " .. typeof(message))
			return nil
		end
	end)
end
group({ "TextChannel.OnIncomingMessage" }, function()
	local general = Chat:WaitForChild("TextChannels", 20):WaitForChild("RBXGeneral", 20)
	general.OnIncomingMessage = function(message)
		say("TextChannel.OnIncomingMessage", typeof(message) == "Instance" and message:IsA("TextChatMessage"),
			"called with " .. typeof(message))
		return nil
	end
	if player.Character == nil then player.CharacterAdded:Wait() end
	task.wait(3) -- a bubble needs the character, and the channel its own source for the player
	general:SendAsync("mif fixture")
end)

group({ "Chat.RegisterChatCallback", "Chat.InvokeChatCallback" }, function()
	local old = game:GetService("Chat")
	local kind = Enum.ChatCallbackType.OnCreatingChatWindow
	local calls = 0
	old:RegisterChatCallback(kind, function()
		calls += 1
		return { MifFixture = 42 }
	end)
	local answer = old:InvokeChatCallback(kind)
	say("Chat.RegisterChatCallback", calls > 0, calls .. " calls")
	say("Chat.InvokeChatCallback", type(answer) == "table" and answer.MifFixture == 42, "answered " .. typeof(answer))
end)

local Actions = game:GetService("ContextActionService")
local function heard(member, wanted)
	return function(name, state, input)
		if state == Enum.UserInputState.Begin then
			say(member, name == wanted and typeof(input) == "Instance", name .. ", " .. input.KeyCode.Name)
		end
		return Enum.ContextActionResult.Pass
	end
end
group({ "ContextActionService.BindAction" }, function()
	Actions:BindAction("MifFixtureK", heard("ContextActionService.BindAction", "MifFixtureK"), false, Enum.KeyCode.K)
end)
group({ "ContextActionService.BindActionAtPriority" }, function()
	Actions:BindActionAtPriority("MifFixtureL", heard("ContextActionService.BindActionAtPriority", "MifFixtureL"), false,
		3000, Enum.KeyCode.L)
end)

group({ "UIDragDetector.AddConstraintFunction", "UIDragDetector.SetDragStyleFunction" }, function()
	local gui = Instance.new("ScreenGui")
	gui.Name, gui.ResetOnSpawn = "MifFixtureGui", false
	local frame = Instance.new("Frame")
	frame.Name, frame.Size, frame.Position = "Drag", UDim2.fromOffset(50, 50), UDim2.fromOffset(460, 220)
	local detector = Instance.new("UIDragDetector")
	detector.DragStyle = Enum.UIDragDetectorDragStyle.Scriptable
	detector.Parent = frame
	frame.Parent = gui
	local constrained, styled = 0, 0
	detector:AddConstraintFunction(1, function(position, rotation)
		constrained += 1
		say("UIDragDetector.AddConstraintFunction", typeof(position) == "UDim2", constrained .. " calls, given a "
			.. typeof(position))
		return position, rotation
	end)
	detector:SetDragStyleFunction(function(at)
		styled += 1
		say("UIDragDetector.SetDragStyleFunction", typeof(at) == "Vector2", styled .. " calls, given a " .. typeof(at))
		return UDim2.fromOffset(10, 0), 0
	end)
	gui.Parent = player:WaitForChild("PlayerGui", 20)
end)
group({ "DragDetector.AddConstraintFunction", "DragDetector.SetDragStyleFunction",
	"DragDetector.SetPermissionPolicyFunction" }, function()
	local part = workspace:WaitForChild("MifFixtureDrag", 40)
	if part == nil then error("the server made no part to drag", 0) end
	dragged(part:WaitForChild("Drag", 10), part.CFrame)
end)
'''


def items(token):
    """What to write for one run, as domain_logic._stage takes it: (class, path, properties, source, attributes)."""
    top = "Workspace.MifScratch." + FOLDER
    on = {"Token": token, "ServerRows": json.dumps(SERVER_ROWS), "ClientRows": json.dumps(CLIENT_ROWS)}
    return [("Folder", top, None, None, on),
            ("Actor", top + ".Worker", None, None, None),
            ("Script", top + ".Worker.Bound", {"RunContext": "Server"}, ACTOR, None),
            ("Script", top + ".Server", {"RunContext": "Server"}, SERVER, None),
            ("Script", top + ".Client", {"RunContext": "Client"}, CLIENT, None)]


def _read(side, member):
    folder = SERVER_OUT if side == "server" else CLIENT_OUT
    return {"read": ["Value"], "target": ["ReplicatedStorage", folder, member.replace(".", "_")], "class": "StringValue",
            "runtime": True, "on": side}


def plan():
    """The members plan of one run: the drags and keys the callbacks wait for, then every value read on its own side."""
    client = {"on": "client"}
    return ([dict(client, wait=16),
             dict(client, cause="mouse_button", at=["@playergui", GUI, "Drag"], seconds=0.5, drag=[40, 0]),
             dict(client, wait=1),
             dict(client, cause="mouse_button", at=["Workspace", PART], runtime=True, seconds=0.5, drag=[30, 0]),
             dict(client, wait=1), dict(client, cause="key", key="K"), dict(client, wait=1),
             dict(client, cause="key", key="L"), dict(client, wait=4)]
            + [_read("client", m) for m in CLIENT_ROWS] + [{"wait": 34}] + [_read("server", m) for m in SERVER_ROWS])


def results(r, token):
    """{member: {"ok", "on", "said"}} of a members run's answer. A value without this run's token is no answer."""
    out = {m: {"ok": False, "on": None, "said": "no value was read"} for m in MEMBERS}
    names = {m.replace(".", "_"): m for m in MEMBERS}
    asked = {i: (s["on"], names[s["target"][2]]) for i, s in enumerate(plan()) if "read" in s}
    for s in (r.get("members") or {}).get("steps") or []:
        if s.get("i") not in asked:
            continue
        side, member = asked[s["i"]]
        said = (s.get("values") or {}).get("Value") if isinstance(s.get("values"), dict) else None
        if not isinstance(said, str) or not said.startswith(token + " "):
            row = {"ok": False, "on": side, "said": "%s" % (s.get("error") or "another run's value: %s" % said)}
        else:
            word, _sp, detail = said[len(token) + 1:].partition(" ")
            row = {"ok": word == "ok", "on": side, "said": detail}
        old = out[member]
        if row["ok"] and not old["ok"] or old["on"] is None:
            out[member] = row
        elif not old["ok"] and not row["ok"]:
            old["said"] += "; %s: %s" % (side, row["said"])
    return out


def proofs(r, token):
    """The members this run proved: ok values, and only from a trusted reply (this run's nonce, not read from a log)."""
    if (r.get("members") or {}).get("trusted") is not True:
        return []
    return sorted(m for m, row in results(r, token).items() if row["ok"])
