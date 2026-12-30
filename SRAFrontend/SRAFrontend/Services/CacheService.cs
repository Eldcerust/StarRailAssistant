using System;
using Microsoft.Extensions.Logging;
using SRAFrontend.Models;
using SRAFrontend.Utils;

namespace SRAFrontend.Services;

public class CacheService(ILogger<CacheService> logger)
{
    public Cache Cache { get; private set; } = new();

    public void Load()
    {
        logger.LogInformation("Loading cache...");
        Cache = DataPersister.LoadCache();
        // WebUI 创建的缓存可能只有配置名列表。
        if (OperatingSystem.IsLinux() && Cache.ConfigNames.Count > 0 &&
            !Cache.ConfigNames.Contains(Cache.CurrentConfigName))
        {
            Cache.CurrentConfigIndex = 0;
            Cache.CurrentConfigName = Cache.ConfigNames[0];
        }
        Cache.LastLaunchTimestamp = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
    }

    public void SaveCache()
    {
        logger.LogInformation("Saving cache...");
        DataPersister.SaveCache(Cache);
    }
}
