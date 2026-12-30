using System.Text.Json;
using Microsoft.Extensions.Logging.Abstractions;
using SRAFrontend.Services;

// 内存 HTTP 处理器，不会访问实际服务或游戏。
Environment.SetEnvironmentVariable("SRA_ATTACH_LOCAL", "1");
var handler = new TestHandler();
var backend = new RemoteBackendService(handler, NullLogger<RemoteBackendService>.Instance);

static void Check(bool result)
{
    if (!result) throw new InvalidOperationException("桌面后端接口测试失败");
}

Check(await backend.TaskRunAsync("Test profile"));
Check(handler.Last == "POST /api/task/run" && handler.Body.GetProperty("configName").GetString() == "Test profile");
Check(await backend.TaskSingleAsync("CosmicStrifeTask", "Test profile"));
Check(handler.Last == "POST /api/task/single" && handler.Body.GetProperty("taskName").GetString() == "CosmicStrifeTask");
Check(await backend.SendInputAsync("extension config set CurrencyWarsPlus {\"开拓者名称\":\"Test user\",\"难度\":0}"));
Check(handler.Last == "PUT /api/extensions/CurrencyWarsPlus/config");
Check(handler.Body.GetProperty("开拓者名称").GetString() == "Test user");
Check(handler.Body.GetProperty("难度").GetInt32() == 0);
Check(await backend.SendInputAsync("extension run CurrencyWarsPlus"));
Check(handler.Last == "POST /api/extensions/CurrencyWarsPlus/run");
Check(await backend.SendInputAsync("extension stop CurrencyWarsPlus"));
Check(handler.Last == "POST /api/extensions/CurrencyWarsPlus/stop");
Check(!await backend.SendInputAsync("serve stop"));
backend.StopBackend();
Check(handler.Last == "POST /api/extensions/CurrencyWarsPlus/stop");
handler.Reject = true;
Check(!await backend.SendInputAsync("extension run CurrencyWarsPlus"));
Check(!await backend.TaskRunAsync("Test profile"));

sealed class TestHandler : HttpMessageHandler, IHttpClientFactory
{
    public string Last { get; private set; } = "";
    public JsonElement Body { get; private set; }
    public bool Reject { get; set; }
    public HttpClient CreateClient(string name) => new(this, false);

    protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
    {
        Last = $"{request.Method} {request.RequestUri!.AbsolutePath}";
        if (request.RequestUri.AbsolutePath.StartsWith("/api/backend/"))
            throw new InvalidOperationException("禁止更改服务端状态");
        if (request.Content != null)
            Body = JsonSerializer.Deserialize<JsonElement>(await request.Content.ReadAsStringAsync(token));
        return new HttpResponseMessage
        {
            Content = new StringContent(Reject ? """{"success":false,"message":"busy"}""" : """{"success":true}""")
        };
    }
}
