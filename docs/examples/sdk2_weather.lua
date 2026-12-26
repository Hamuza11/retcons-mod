-- Addon SDK 2.0 example. Copy this file to data/lua/autorun/weather_notes.lua on a PSP (or add it to a
-- server's data folder). It uses the living world, notifications, particles and the BlueprintPlaced hook.

print("Addon SDK " .. engine.SDKVersion())

-- When the host places a client blueprint, tell everyone and add a small spark burst on the host.
hook.Add("BlueprintPlaced", "weather_notes", function(ply, props)
    PrintMessage(HUD_PRINTTALK, ply:Nick() .. " built " .. props .. " props")
    if game.GetWeather() == "rain" then
        game.Notify("It is raining - build under cover!")
    end
    if CLIENT then
        effects.Spawn("sparks", ply:GetPos() + Vector(0, 0, 40), 1.2)
    end
end)

-- Every 5 minutes, swap between clear and rain (single player or the host; clients ignore the call).
timer.Create("weather_notes_cycle", 300, 0, function()
    if not SERVER then return end
    game.SetWeather(game.GetWeather() == "rain" and "clear" or "rain")
end)

-- At 18:30 (sunset) show a note once on this PSP. The host sets the hour; clients only read it.
local sunset_noted = false
hook.Add("Think", "weather_notes_sunset", function()
    if not CLIENT then return end
    local hour = game.GetWorldHour()
    if hour >= 18.5 and hour < 18.7 and not sunset_noted then
        sunset_noted = true
        game.Notify("The sun is going down")
    elseif hour < 18.0 or hour > 20.0 then
        sunset_noted = false
    end
end)
