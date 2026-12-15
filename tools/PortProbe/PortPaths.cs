using System;
using System.IO;
namespace ULTRAKILL.MacPort
{
    public static class PortPaths
    {
        // The launcher sets this only for a managed app beside the Windows game.
        static readonly string steamRoot = Environment.GetEnvironmentVariable("ULTRAKILL_MAC_STEAM_ROOT");

        public static string Saves(string local) => string.IsNullOrEmpty(steamRoot)
            ? local : Path.Combine(steamRoot, "Saves");

        public static string Preferences(string local) => string.IsNullOrEmpty(steamRoot)
            ? local : Path.Combine(steamRoot, "Preferences", "Prefs.json");

        public static string Diagnostics(string applicationDataPath)
        {
            string selected = Environment.GetEnvironmentVariable("ULTRAKILL_MAC_DIAGNOSTICS_PATH");
            if (!string.IsNullOrEmpty(selected)) return selected;
            for (var directory = new DirectoryInfo(applicationDataPath); directory != null; directory = directory.Parent)
                if (directory.Name.EndsWith(".app", StringComparison.OrdinalIgnoreCase) && directory.Parent != null)
                    return Path.Combine(directory.Parent.FullName, "diagnostics");
            throw new InvalidOperationException("No Mac application bundle in data path.");
        }
    }
}
