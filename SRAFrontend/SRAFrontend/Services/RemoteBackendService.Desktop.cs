using System;
using System.IO;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using Microsoft.Extensions.Logging;
using SRAFrontend.Data;
using SRAFrontend.Localization;

namespace SRAFrontend.Services;

public partial class RemoteBackendService
{
    private static string ExtensionPath(string id, string operation) =>
        $"api/extensions/{Uri.EscapeDataString(id)}/{operation}";

    private async Task<bool> SubmitAsync(string path, object payload)
    {
        try
        {
            await CloudPostAsync(path, payload);
            return true;
        }
        catch (Exception error)
        {
            logger.LogWarning(error, "Request failed: {Path}", path);
            Outputted?.Invoke(error.Message);
            return false;
        }
    }

    // 服务器可能使用不同语言。仅对同一仓库内置的扩展应用桌面语言，不改后端设置。
    private JsonNode? ReadTranslations(string id)
    {
        if (!DataPath.AttachLocalServer || Resources.Culture is not { } culture) return null;
        var folder = id switch
        {
            "CurrencyWarsPlus" => "currency_wars_plus",
            "AccountSwitch" => "account_switch",
            "AutoPlayer" => "auto_player",
            "AutoPlot" => "auto_plot",
            "WarpForecast" => "warp_forecast",
            _ => null
        };
        if (folder is null) return null;
        var path = Path.Combine(DataPath.AppRoot, "extensions", folder, "locales", culture.Name + ".json");
        try
        {
            return File.Exists(path) ? JsonNode.Parse(File.ReadAllText(path)) : null;
        }
        catch (Exception error) when (error is IOException or JsonException)
        {
            logger.LogWarning(error, "Cannot load translations: {Path}", path);
            return null;
        }
    }
}
