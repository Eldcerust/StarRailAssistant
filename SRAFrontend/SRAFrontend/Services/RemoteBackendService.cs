using System.Text.Json.Nodes;
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Net.Http.Json;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Extensions.Logging;
using SRAFrontend.Data;
using SRAFrontend.Models;
using SRAFrontend.Localization;

namespace SRAFrontend.Services;

/// <summary>
/// 通过 HTTP 连接远程 Server 的 <see cref="IBackendService"/> 实现。
/// StartBackend 连接 SSE 日志流，TaskRun / TaskStop 调用对应 REST API。
/// </summary>
public partial class RemoteBackendService(IHttpClientFactory httpClientFactory, ILogger<RemoteBackendService> logger)
    : IBackendService
{
    private CancellationTokenSource? _sseCts;

    /// <summary>远程服务器基础地址，例如 http://192.168.1.100:5073</summary>
    public string BaseUrl { get; set; } = "http://localhost:5073";
    public string CloudBaseUrl => BaseUrl;

    private HttpClient Client => httpClientFactory.CreateClient("GlobalClient");

    public event PropertyChangedEventHandler? PropertyChanged;
    public event Action<string>? Outputted;

    /// <summary>
    ///     远程后端只提供 SSE 日志流（等价于 stderr），不存在独立的 stdout 通道，
    ///     因此该事件保留为空实现（仅用于满足 <see cref="IBackendService" /> 契约）。
    /// </summary>
    public event Action<string>? StandardOutputted
    {
        add { }
        remove { }
    }

    public bool IsTaskRunning
    {
        get;
        set
        {
            if (field == value) return;
            field = value;
            PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(nameof(IsTaskRunning)));
        }
    }

    public Task<R?> SendInputAndWaitObjectAsync(string command, TimeSpan? timeout = null)
    {
        return Task.FromResult<R?>(new R(false, "CLI commands require a standalone backend."));
    }

    public bool StartBackend(string arguments)
    {
        if (_sseCts is not null) return true;

        _sseCts = new CancellationTokenSource();
        _ = ConnectAndRunAsync(_sseCts.Token);
        logger.LogInformation("Connecting to remote server at {BaseUrl}", BaseUrl);
        return true;
    }

    public bool StopBackend()
    {
        if (_sseCts is null) return false;
        _sseCts.Cancel();
        _sseCts.Dispose();
        _sseCts = null;
        IsTaskRunning = false;
        logger.LogInformation("Disconnected from remote server");
        return true;
    }

    public async Task<bool> RestartBackendAsync(string arguments)
    {
        StopBackend();
        await Task.Delay(200);
        return StartBackend(arguments);
    }

    public async Task<bool> TaskRunAsync(string? configName)
    {
        try
        {
            if (DataPath.AttachLocalServer)
                return await SubmitAsync("api/task/run", new { configName });
            object payload;
            if (string.IsNullOrEmpty(configName))
            {
                // 运行全部配置
                payload = new { };
            }
            else
            {
                // 从本地加载完整配置，发送给远程服务器
                var configPath = Path.Combine(DataPath.ConfigsDir, $"{configName}.json");
                if (!File.Exists(configPath))
                {
                    logger.LogError("Config file not found: {ConfigPath}", configPath);
                    return false;
                }

                var json = await File.ReadAllTextAsync(configPath);
                var config = JsonSerializer.Deserialize<TasksConfig>(json);
                if (config is null)
                {
                    logger.LogError("Failed to deserialize config: {ConfigName}", configName);
                    return false;
                }

                payload = new { Config = config, Persist = true };
            }

            var content = new StringContent(JsonSerializer.Serialize(payload), Encoding.UTF8, "application/json");
            var response = await Client.PostAsync($"{BaseUrl}/api/task/run", content);

            if (response.IsSuccessStatusCode)
            {
                logger.LogInformation("Task run command sent (config: {Config})", configName ?? "all");
                return true;
            }

            logger.LogWarning("Task run failed: {StatusCode}", response.StatusCode);
            return false;
        }
        catch (Exception ex)
        {
            logger.LogError(ex, "Failed to call Task/run");
            return false;
        }
    }

    public Task<string?> TaskListAsync()
    {
        return Task.FromResult<string?>(null);
    }

    public async Task<bool> TaskStopAsync()
    {
        try
        {
            if (DataPath.AttachLocalServer) return await SubmitAsync("api/task/stop", new { });
            var response = await Client.PostAsync($"{BaseUrl}/api/task/stop", null);

            if (response.IsSuccessStatusCode)
            {
                logger.LogInformation("Task stop command sent");
                return true;
            }

            logger.LogWarning("Task stop failed: {StatusCode}", response.StatusCode);
            return false;
        }
        catch (Exception ex)
        {
            logger.LogError(ex, "Failed to call Task/stop");
            return false;
        }
    }

    public async Task<R> GetTaskStatusAsync()
    {
        return await Client.GetFromJsonAsync<R>($"{BaseUrl}/api/task/status")
            ?? new R(false, "Empty task status");
    }

    public async Task<Strategy[]> GetStrategiesAsync()
    {
        if (!DataPath.AttachLocalServer) return [];
        var strategies = new List<Strategy>();
        var folder = Path.Combine(DataPath.AppRoot, "tasks", "currency_wars", "strategies");
        foreach (var path in Directory.GetFiles(folder, "*.json").Order(StringComparer.Ordinal))
        {
            try
            {
                var item = JsonSerializer.Deserialize<Strategy>(await File.ReadAllTextAsync(path));
                if (item is null) continue;
                item.FileName = Path.GetFileNameWithoutExtension(path);
                strategies.Add(item);
            }
            catch (Exception ex) when (ex is IOException or JsonException)
            {
                logger.LogWarning(ex, "Cannot load strategy {File}", path);
            }
        }
        return strategies.ToArray();
    }

    public Task<R?> InstallStrategyAsync(string filePath)
    {
        if (!DataPath.AttachLocalServer) return Task.FromResult<R?>(null);
        try
        {
            if (!string.Equals(Path.GetExtension(filePath), ".json", StringComparison.OrdinalIgnoreCase))
                return Task.FromResult<R?>(new R(false, "Expected a JSON strategy file."));
            var folder = Path.Combine(DataPath.AppRoot, "tasks", "currency_wars", "strategies");
            var strategy = JsonSerializer.Deserialize<Strategy>(File.ReadAllText(filePath));
            if (strategy is null || string.IsNullOrWhiteSpace(strategy.Title))
                return Task.FromResult<R?>(new R(false, "Missing strategy title."));
            File.Copy(filePath, Path.Combine(folder, Path.GetFileName(filePath)), overwrite: false);
            return Task.FromResult<R?>(new R(true, "OK"));
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException)
        {
            return Task.FromResult<R?>(new R(false, error.Message));
        }
    }

    public async Task<TpTask[]> GetTpConfigAsync()
    {
        if (!DataPath.AttachLocalServer) return [];
        var file = Path.Combine(DataPath.AppDataDir, "cache", "desktop-stages.json");
        return JsonSerializer.Deserialize<TpTask[]>(await File.ReadAllTextAsync(file)) ?? [];
    }

    public async Task<(string Message, byte[])> GetGameScreenshotBytesAsync()
    {
        try { return ("success", await GetCloudScreenshotAsync()); }
        catch (Exception ex) { return (ex.Message, []); }
    }

    public async Task<ExtensionInfo[]> GetExtensionsAsync()
    {
        var data = await CloudGetAsync("api/extensions");
        var extensions = data?.Deserialize<ExtensionInfo[]>(JsonSerializerOptions.Web) ?? [];
        foreach (var item in extensions)
        {
            if (ReadTranslations(item.Id) is not { } labels) continue;
            item.Name = labels["name"]?.GetValue<string>() ?? item.Name;
            item.Description = labels["description"]?.GetValue<string>() ?? item.Description;
        }
        return extensions;
    }

    public async Task<ExtensionSchema?> GetExtensionSchemaAsync(string extensionId)
    {
        var data = await CloudGetAsync(ExtensionPath(extensionId, "schema"));
        var schema = data?.Deserialize<ExtensionSchema>(JsonSerializerOptions.Web);
        if (schema is null || ReadTranslations(extensionId) is not { } labels) return schema;
        foreach (var (key, field) in schema.Properties)
        {
            field.Title = labels[key + ".title"]?.GetValue<string>() ?? field.Title;
            field.Description = labels[key + ".description"]?.GetValue<string>() ?? field.Description;
            if (labels[key + ".labels"] is JsonArray names && field.Enum?.Count == names.Count)
                field.EnumLabels = names.Deserialize<List<string>>();
        }
        return schema;
    }

    public async Task<string?> GetExtensionConfigAsync(string extensionId)
    {
        var data = await CloudGetAsync(ExtensionPath(extensionId, "config"));
        return data is JsonValue value ? value.GetValue<string>() : data?.ToJsonString();
    }

    public Task<string?> SendInputAndWaitOutputAsync(string command, TimeSpan? timeout = null)
    {
        logger.LogWarning("SendCommandAndWaitOutput is not implemented for remote backend");
        return Task.FromResult<string?>(null);
    }

    public Task<R<ExtensionMarketItem[]>?> SearchExtensionsAsync(string keyword, bool refresh = false)
    {
        logger.LogWarning("SearchExtensions is not implemented for remote backend");
        return Task.FromResult<R<ExtensionMarketItem[]>?>(
            new R<ExtensionMarketItem[]>(false, "远程后端暂不支持扩展市场", []));
    }

    public Task<R?> InstallExtensionAsync(string identifier, string? proxy = null, bool refresh = false)
    {
        logger.LogWarning("InstallExtension is not implemented for remote backend");
        return Task.FromResult<R?>(new R(false, "远程后端暂不支持扩展市场"));
    }

    public Task<R?> UpgradeExtensionAsync(string? identifier = null, bool all = false,
                                          string? proxy = null, bool refresh = false)
    {
        logger.LogWarning("UpgradeExtension is not implemented for remote backend");
        return Task.FromResult<R?>(new R(false, "远程后端暂不支持扩展市场"));
    }

    public Task<R?> UninstallExtensionAsync(string identifier)
    {
        logger.LogWarning("UninstallExtension is not implemented for remote backend");
        return Task.FromResult<R?>(new R(false, "远程后端暂不支持扩展市场"));
    }

    public async Task<JsonNode?> CloudGetAsync(string path)
    {
        using var response = await Client.GetAsync(new Uri(new Uri(BaseUrl.TrimEnd('/') + "/"), path.TrimStart('/')));
        return await ReadCloudDataAsync(response);
    }

    public async Task<JsonNode?> CloudPostAsync(string path, object? body = null)
    {
        using var response = await Client.PostAsJsonAsync(new Uri(new Uri(BaseUrl.TrimEnd('/') + "/"), path.TrimStart('/')), body ?? new { });
        return await ReadCloudDataAsync(response);
    }

    public async Task<JsonNode?> CloudPutAsync(string path, object body)
    {
        using var response = await Client.PutAsJsonAsync(new Uri(new Uri(BaseUrl.TrimEnd('/') + "/"), path.TrimStart('/')), body);
        return await ReadCloudDataAsync(response);
    }

    public async Task CloudDeleteAsync(string path)
    {
        using var response = await Client.DeleteAsync(new Uri(new Uri(BaseUrl.TrimEnd('/') + "/"), path.TrimStart('/')));
        await ReadCloudDataAsync(response);
    }

    public async Task<byte[]> GetCloudScreenshotAsync()
    {
        using var response = await Client.GetAsync(new Uri(new Uri(BaseUrl.TrimEnd('/') + "/"), "api/backend/screenshot"));
        response.EnsureSuccessStatusCode();
        return await response.Content.ReadAsByteArrayAsync();
    }

    public Task<JsonNode?> CallCloudOperatorAsync(string method, object parameters) =>
        CloudPostAsync("api/operator/call", new { method, @params = parameters });

    private static async Task<JsonNode?> ReadCloudDataAsync(HttpResponseMessage response)
    {
        var text = await response.Content.ReadAsStringAsync();
        response.EnsureSuccessStatusCode();
        var envelope = JsonNode.Parse(text);
        if (envelope?["success"]?.GetValue<bool>() == false)
            throw new InvalidOperationException(envelope["message"]?.GetValue<string>() ?? "CloudGame request failed.");
        return envelope?["data"]?.DeepClone();
    }

    public async Task<R?> OperatorCallAsync(string method, object? parameters)
    {
        try { return new R(true, "OK", await CallCloudOperatorAsync(method, parameters ?? new { })); }
        catch (Exception ex) { return new R(false, ex.Message); }
    }

    public Task<T?> SendInputAndWaitObjectAsync<T>(string command, TimeSpan? timeout = null)
    {
        return Task.FromResult<T?>(default);
    }

    public async Task<bool> SendInputAsync(string input)
    {
        // 仅映射桌面扩展卡片发送的固定命令，JSON 内容可包含空格。
        var parts = input.Split(' ', 5, StringSplitOptions.RemoveEmptyEntries);
        try
        {
            switch (parts)
            {
                case ["extension", "config", "set", var id, var json]:
                    await CloudPutAsync(ExtensionPath(id, "config"), JsonSerializer.Deserialize<JsonElement>(json));
                    return true;
                case ["extension", "run" or "stop", var id]:
                    return await SubmitAsync(ExtensionPath(id, parts[1]), new { });
                case ["extension", "enable" or "disable", var id]:
                    var current = await GetExtensionConfigAsync(id);
                    if (current is null || JsonNode.Parse(current) is not JsonObject config) return false;
                    config["enabled"] = parts[1] == "enable";
                    await CloudPutAsync(ExtensionPath(id, "config"), config);
                    return true;
                default:
                    return false;
            }
        }
        catch (Exception ex)
        {
            logger.LogWarning(ex, "Extension request failed");
            Outputted?.Invoke(ex.Message);
            return false;
        }
    }

    public bool SendInput(string input)
    {
        logger.LogWarning("SendInput is not implemented for remote backend");
        return false;
    }

    public Task<bool> TaskSingleAsync(string taskName, string? configName)
    {
        return SubmitAsync("api/task/single", new { taskName, configName });
    }

    /// <summary>
    /// 连接到远程服务器：先同步当前任务状态，然后订阅 SSE 日志流。
    /// </summary>
    private async Task ConnectAndRunAsync(CancellationToken ct)
    {
        try
        {
            while (!ct.IsCancellationRequested)
            {
                try
                {
                    await SyncStatusAsync(ct);
                    if (DataPath.AttachLocalServer && await CloudGetAsync("api/backend/logs?count=30") is JsonArray lines)
                        foreach (var line in lines) Outputted?.Invoke(line?.ToString() ?? "");
                    await SubscribeLogStreamAsync(ct);
                    await Task.Delay(1000, ct);
                }
                catch (OperationCanceledException) when (ct.IsCancellationRequested)
                {
                    break;
                }
                catch (Exception ex)
                {
                    logger.LogWarning(ex, "SSE connection lost, reconnecting in 3s...");
                    Outputted?.Invoke(Resources.RemoteBackendReconnectMessage);
                    await Task.Delay(3000, ct);
                }
            }
        }
        catch (OperationCanceledException)
        {
            // 正常退出
        }
    }

    /// <summary>调用 GET /api/task/status 同步当前任务运行状态（解析 R 信封中的 data.status）。</summary>
    private async Task SyncStatusAsync(CancellationToken ct)
    {
        try
        {
            using var document = await Client.GetFromJsonAsync<JsonDocument>($"{BaseUrl}/api/task/status", ct);
            var root = document?.RootElement;
            IsTaskRunning = root is { ValueKind: JsonValueKind.Object } rootElement
                && rootElement.TryGetProperty("data", out var data)
                && data.ValueKind == JsonValueKind.Object
                && data.TryGetProperty("status", out var status)
                && status.GetString() == "running";
        }
        catch (Exception ex)
        {
            logger.LogWarning(ex, "Failed to sync task status from remote server");
        }
    }

    /// <summary>订阅 GET /api/backend/logs/stream SSE 流，解析日志并更新任务状态。</summary>
    private async Task SubscribeLogStreamAsync(CancellationToken ct)
    {
        var request = new HttpRequestMessage(HttpMethod.Get, $"{BaseUrl}/api/backend/logs/stream");
        using var response = await Client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, ct);
        response.EnsureSuccessStatusCode();

        await using var stream = await response.Content.ReadAsStreamAsync(ct);
        using var reader = new StreamReader(stream);

        while (!ct.IsCancellationRequested)
        {
            var line = await reader.ReadLineAsync(ct);
            if (line is null) break;

            if (!line.StartsWith("data:", StringComparison.Ordinal)) continue;
            var data = line[5..].TrimStart();

            if (data.Contains(IBackendService.StartMarker))
                IsTaskRunning = true;
            else if (data.Contains(IBackendService.DoneMarker))
                IsTaskRunning = false;

            Outputted?.Invoke(data);
        }
    }
}
