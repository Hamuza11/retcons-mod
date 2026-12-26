-- King of the Hill: free-for-all. One hill is picked each round; be the only player inside it to
-- score 1 point a second. If two or more players are in the hill, it is contested and nobody scores.
-- First to 90 points wins, or the highest score after 8 minutes. Rounds restart after 8 seconds.
-- On your own, Combine soldiers fill in as opponents, but they do not score or contest the hill.
GM.Name = "King of the Hill"
GM.RespawnTime = 3 -- X respawns you this long after you die

local SCORE_LIMIT = 90
local ROUND_TIME = 480 -- 8 minutes
local OVER_TIME = 8
local HILL_RADIUS = 240
local BOTS = 3 -- Combine soldiers when you're on your own

-- The rules (single player, the host, or a dedicated server) ---------------------------------------------

local state = {phase = "play", round = 0, ends = 0, hill = nil, scores = {}, winner = 0}

local function spawn_spots()
    local spots = {}
    for _, sp in ipairs(game.GetSpawnPoints()) do spots[#spots + 1] = sp end
    for _ = 1, 8 do
        local p = navmesh.GetRandomPoint()
        if p then spots[#spots + 1] = {pos = p, yaw = math.random(0, 359)} end
    end
    return spots
end

-- Put the hill on the floor, so a marker prop can sit there and feet on the floor count as inside
local function floor_at(p)
    local tr = util.TraceLine({start = p + Vector(0, 0, 200), endpos = p - Vector(0, 0, 400)})
    if tr.Hit and tr.Fraction > 0 then return tr.HitPos end
    return p
end

local function pick_hill()
    local spots = game.GetSpawnPoints()
    local c = nil
    if math.random() < 0.5 then
        for _ = 1, 8 do
            local p = navmesh.GetRandomPoint()
            if p then
                c = p
                break
            end
        end
    end
    if not c and #spots > 0 then c = spots[math.random(#spots)].pos end
    if not c then c = navmesh.GetRandomPoint() end
    if not c then
        local p = player.GetAll()[1]
        c = p and p:GetPos() or Vector(0, 0, 64)
    end
    return floor_at(c)
end

local function add_marker(center)
    -- A bright, frozen prop marks the hill. If the map pack lacks both models, the HUD still shows
    -- the distance. game.CleanUpMap() clears it when the next round starts.
    local marker = ents.Create("Wood Crate", center + Vector(0, 0, 26), 0)
    if not marker then marker = ents.Create("Traffic Cone", center + Vector(0, 0, 20), 0) end
    if marker then
        marker:SetColor(255, 220, 0)
        marker:Freeze(true)
    end
end

local function set_hill(center)
    state.hill = center
    SetGlobalFloat("koth_x", center.x)
    SetGlobalFloat("koth_y", center.y)
    SetGlobalFloat("koth_z", center.z)
    SetGlobalFloat("koth_radius", HILL_RADIUS)
    add_marker(center)
end

local function finish(winner)
    if state.phase ~= "play" then return end
    state.phase = "over"
    state.ends = CurTime() + OVER_TIME
    if winner then
        state.winner = winner:UserID() + 1
        local points = state.scores[winner:UserID()] or 0
        PrintMessage(HUD_PRINTCENTER, winner:Nick() .. " takes the hill with " .. points .. " points!")
    else
        state.winner = -1
        PrintMessage(HUD_PRINTCENTER, "Time's up - nobody wins")
    end
    SetGlobalString("koth_phase", "over")
    SetGlobalInt("koth_winner", state.winner)
    SetGlobalFloat("koth_end", state.ends)
    for _, p in ipairs(player.GetAll()) do p:Freeze(true) end
    for _, n in ipairs(npc.GetAll()) do n:Remove() end
end

local function finish_by_time()
    local best, best_score, tied = nil, -1, false
    for _, p in ipairs(player.GetAll()) do
        local s = state.scores[p:UserID()] or 0
        if s > best_score then
            best, best_score, tied = p, s, false
        elseif s == best_score then
            tied = true
        end
    end
    if best_score <= 0 or tied then best = nil end
    finish(best)
end

local function start_round()
    game.CleanUpMap() -- removes the old marker, bots and any stray spawned props
    state.phase = "play"
    state.round = state.round + 1
    state.winner = 0
    state.scores = {}
    state.ends = CurTime() + ROUND_TIME
    SetGlobalString("koth_phase", "play")
    SetGlobalInt("koth_round", state.round)
    SetGlobalInt("koth_winner", 0)
    SetGlobalFloat("koth_end", state.ends)
    set_hill(pick_hill())
    PrintMessage(HUD_PRINTCENTER, "King of the Hill: first to " .. SCORE_LIMIT .. " points!")
    for _, p in ipairs(player.GetAll()) do
        p:SetNWInt("koth_score", 0)
        p:SetFrags(0)
        p:SetDeaths(0)
        p:Freeze(false)
        p:Spawn()
    end
end

-- On your own: a few Combine soldiers to fight. They never score or contest the hill.
local function ensure_bots()
    local all = player.GetAll()
    if #all ~= 1 or state.phase ~= "play" then
        for _, n in ipairs(npc.GetAll()) do n:Remove() end
        return
    end
    local count = npc.Count()
    if count >= BOTS then return end
    local me = all[1]
    local far = {}
    for _, sp in ipairs(spawn_spots()) do
        if sp.pos:Distance(me:GetPos()) > 500 then far[#far + 1] = sp.pos end
    end
    local nav = navmesh.GetRandomPoint()
    if nav and nav:Distance(me:GetPos()) > 500 then far[#far + 1] = nav end
    if #far == 0 then return end
    for _ = 1, BOTS - count do
        local spot = far[math.random(#far)]
        if npc.Spawn("Combine", spot, math.random(0, 359)) then count = count + 1 end
    end
end

local function tick()
    local now = CurTime()
    if state.phase == "over" then
        if now >= state.ends then start_round() end
        return
    end
    if now >= state.ends then
        finish_by_time()
        return
    end
    local inside = {}
    for _, p in ipairs(player.GetAll()) do
        local slot = p:UserID()
        if state.scores[slot] == nil then
            state.scores[slot] = 0
            p:SetNWInt("koth_score", 0)
        end
        if p:Alive() and state.hill and p:GetPos():Distance(state.hill) <= HILL_RADIUS then
            inside[#inside + 1] = p
        end
    end
    -- Alone in the hill: 1 point. Two or more players: contested, nobody scores. Bots do not count.
    if #inside == 1 then
        local p = inside[1]
        local slot = p:UserID()
        local score = (state.scores[slot] or 0) + 1
        state.scores[slot] = score
        p:SetNWInt("koth_score", score)
        if score >= SCORE_LIMIT then
            finish(p)
            return
        end
    end
    ensure_bots()
end

function GM:Initialize()
    if not SERVER then return end
    timer.Create("koth_tick", 1, 0, tick)
    start_round()
end

function GM:PlayerInitialSpawn(ply)
    state.scores[ply:UserID()] = 0
    ply:SetNWInt("koth_score", 0)
end

function GM:PlayerDisconnected(ply)
    state.scores[ply:UserID()] = nil
end

-- Spawn away from the hill and from the other players
function GM:PlayerSelectSpawn(ply)
    local spots = spawn_spots()
    local best, best_score = nil, -math.huge
    for _, sp in ipairs(spots) do
        local score = math.Rand(0, 50)
        if state.hill then score = score + sp.pos:Distance(state.hill) end
        for _, o in ipairs(player.GetAll()) do
            if o ~= ply and o:Alive() then score = score + o:GetPos():Distance(sp.pos) * 0.5 end
        end
        if score > best_score then best, best_score = sp, score end
    end
    if best then return best.pos, best.yaw end
end

local function loadout(ply)
    ply:StripWeapons()
    for _, w in ipairs({"crowbar", "pistol", "smg", "shotgun", "357", "grenade"}) do ply:Give(w) end
    ply:SelectWeapon("smg")
end

function GM:PlayerSpawn(ply)
    ply:SetMaxHealth(100)
    ply:SetHealth(100)
    ply:Freeze(false)
    loadout(ply)
    if state.phase == "over" then ply:Freeze(true) end
end

function GM:PlayerDeath(victim, inflictor, attacker)
    victim:AddDeaths(1)
    if IsValid(attacker) and attacker ~= victim then
        attacker:AddFrags(1)
        PrintMessage(HUD_PRINTTALK, attacker:Nick() .. " killed " .. victim:Nick())
    else
        PrintMessage(HUD_PRINTTALK, victim:Nick() .. " died")
    end
end

function GM:OnNPCKilled(npc, attacker)
    if IsValid(attacker) then attacker:AddFrags(1) end
end

-- Every PSP: the HUD -------------------------------------------------------------------------------------

local YELLOW, WHITE, GREY = Color(255, 220, 0), Color(255, 255, 255), Color(200, 200, 200)

function GM:HUDPaint()
    local me = LocalPlayer()
    if not me then return end
    local phase = GetGlobalString("koth_phase", "play")
    local winner = GetGlobalInt("koth_winner", 0)
    local left = math.max(0, GetGlobalFloat("koth_end") - CurTime())
    local line
    if phase == "over" then
        line = "Next round in " .. math.ceil(left)
    else
        line = string.ToMinutesSeconds(left) .. "   First to " .. SCORE_LIMIT
    end
    draw.RoundedBox(6, 150, 4, 180, 36, Color(0, 0, 0, 150))
    draw.Text(240, 6, "KING OF THE HILL", YELLOW, TEXT_ALIGN_CENTER, "bold")
    draw.Text(240, 22, line, WHITE, TEXT_ALIGN_CENTER)

    -- Small leaderboard, top three scores
    local list = {}
    for _, p in ipairs(player.GetAll()) do
        list[#list + 1] = {name = p:Nick(), score = p:GetNWInt("koth_score", 0)}
    end
    table.sort(list, function(a, b) return a.score > b.score end)
    for k = 1, math.min(3, #list) do
        local color = k == 1 and YELLOW or GREY
        draw.Text(12, 6 + (k - 1) * 14, k .. ". " .. list[k].name .. "  " .. list[k].score, color)
    end

    local score = me:GetNWInt("koth_score", 0)
    local hill = Vector(GetGlobalFloat("koth_x"), GetGlobalFloat("koth_y"), GetGlobalFloat("koth_z"))
    local radius = GetGlobalFloat("koth_radius", HILL_RADIUS)
    local status
    if phase == "over" then
        if winner > 0 then
            local wp = player.GetBySlot(winner - 1)
            status = wp and (wp:Nick() .. " wins!") or "A player wins!"
        else
            status = "Nobody wins"
        end
    elseif not me:Alive() then
        status = "Respawning..."
    else
        local dist = me:GetPos():Distance(hill)
        if dist <= radius then
            local inside = 0
            for _, p in ipairs(player.GetAll()) do
                if p:Alive() and p:GetPos():Distance(hill) <= radius then inside = inside + 1 end
            end
            if inside > 1 then
                status = "Hill contested - nobody scores"
            else
                status = "In the hill! +1 point a second"
            end
        else
            status = math.floor(dist / 40 + 0.5) .. " m away"
        end
    end
    draw.RoundedBox(6, 150, 204, 180, 36, Color(0, 0, 0, 150))
    draw.Text(240, 207, "Score: " .. score .. " / " .. SCORE_LIMIT, YELLOW, TEXT_ALIGN_CENTER, "bold")
    draw.Text(240, 222, status, WHITE, TEXT_ALIGN_CENTER)
end
