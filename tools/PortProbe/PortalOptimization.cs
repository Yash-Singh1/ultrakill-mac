using System.IO;
using UnityEngine;

namespace ULTRAKILL.MacPort
{
    // Enabled in ordinary builds. Isolated benchmark helpers opt in explicitly.
    public sealed class PortalOptimization : MonoBehaviour
    {
        public static bool Installed { get; private set; }
        public static string Caption => "Portal optimization enabled";
        // Pass the opt-in bit through the existing Burst signature. The query
        // restores the original positive threshold for every direct view.
        public static float PortalArea(float pixels) =>
            pixels > 0 && (SceneHelper.CurrentScene ?? "").StartsWith("Level 8-", System.StringComparison.Ordinal)
                ? -pixels : pixels;
#if FRAUD_TEST_TOOLS
        internal static bool CompareOriginalPasses;
        internal static int SkippedGas, SkippedBlood;
#endif
        // The CPU path draws a mesh for blood and never writes gasoline.
        // Both composite shaders discard every pixel of a freshly cleared target.
        public static bool SkipPortalGas(BloodsplatterManager manager)
        {
#if FRAUD_TEST_TOOLS
            if (CompareOriginalPasses) return false;
#endif
            if (manager.usedComputeShadersAtStart) return false;
#if FRAUD_TEST_TOOLS
            SkippedGas++;
#endif
            return true;
        }
        public static bool SkipPortalBlood(BloodsplatterManager manager)
        {
#if FRAUD_TEST_TOOLS
            if (CompareOriginalPasses) return false;
#endif
            if (manager.usedComputeShadersAtStart || !manager.totalStainMesh || manager.totalStainMesh.vertexCount != 0)
                return false;
#if FRAUD_TEST_TOOLS
            SkippedBlood++;
#endif
            return true;
        }
        public static void Install(GameObject root)
        {
#if !PORTAL_OPTIMIZATION
            // Optional experiment helpers enable this only in marked bundles.
            DirectoryInfo bundle=new DirectoryInfo(Application.dataPath);
            while(bundle!=null && !bundle.Name.EndsWith(".app",System.StringComparison.OrdinalIgnoreCase)) bundle=bundle.Parent;
            if(bundle==null || !File.Exists(Path.Combine(bundle.FullName,"Contents/Resources/portal-cache-test.json"))) return;
#endif
            Installed=true;
            PortalVisibilityCache.Enabled=true;
            PortalVisibilityCache.Invalidate();
            root.AddComponent<PortalOptimization>();
#if PORTAL_OPTIMIZATION
            UnityEngine.SceneManagement.SceneManager.sceneLoaded += IntroWarmup.OnLoad;
#endif
            Debug.Log("[MacPortals] Portal visibility cache enabled.");
        }
        void OnDestroy()
        {
            Installed=false;
            PortalVisibilityCache.Enabled=false;
            PortalVisibilityCache.Invalidate();
        }
    }
}
