#if PORTAL_OPTIMIZATION
using System;
using System.Collections.Generic;
using ULTRAKILL.Portal;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;

namespace ULTRAKILL.MacPort
{
    internal static class IntroWarmup
    {
        // Addressables uses this scene name for the supported 8-3 depot.
        const string ShiftingArena = "4d0787cb97dbde141b6957720788c4dd";

        public static void OnLoad(Scene scene, LoadSceneMode mode)
        {
            if (scene.name != ShiftingArena || SystemInfo.graphicsDeviceType != GraphicsDeviceType.Metal) return;
            if (!MonoSingleton<PortalManagerV2>.TryGetInstance(out var manager) || !manager.render) return;
            SceneManager.sceneLoaded -= OnLoad;
            var start = Time.realtimeSinceStartupAsDouble;
            var targets = new List<RenderTexture>(5);
            RenderTexture Target(RenderTextureFormat format, int bits = 0)
            {
                var rt = RenderTexture.GetTemporary(16, 16, bits, format);
                targets.Add(rt);
                return rt;
            }
            var portal = new Mesh();
            try
            {
                using var cmd = new CommandBuffer { name = "8-3 shader warmup" };
                // Match the attachments used by PostProcessV2 and PortalRenderV2.
                var color = Target(RenderTextureFormat.ARGB32);
                var outline = Target(RenderTextureFormat.RG16);
                var depth = Target(RenderTextureFormat.Depth, 32);
                var mask = Target(RenderTextureFormat.ARGB64);
                var world = new RenderTargetIdentifier[] { color, outline, Target(RenderTextureFormat.RGB565) };
                cmd.SetRenderTarget(world, depth);
                cmd.ClearRenderTarget(true, true, Color.clear);
                bool fog = Shader.IsKeywordEnabled("FOG_LINEAR");
                bool lights = Shader.IsKeywordEnabled("PORTAL_LIGHTS");
                cmd.EnableShaderKeyword("FOG_LINEAR");
                cmd.EnableShaderKeyword("PORTAL_LIGHTS");
                int count = DrawIntro(cmd, scene);
                if (!fog) cmd.DisableShaderKeyword("FOG_LINEAR");
                if (!lights) cmd.DisableShaderKeyword("PORTAL_LIGHTS");

                // Degenerate triangle with the game's portal vertex layout.
                portal.SetVertexBufferParams(3, new VertexAttributeDescriptor(VertexAttribute.Position),
                    new VertexAttributeDescriptor(VertexAttribute.TexCoord0, VertexAttributeFormat.Float16, 2));
                portal.SetVertexBufferData(new float[12], 0, 0, 12);
                portal.triangles = new[] { 0, 1, 2 };
                var renderer = manager.render;
                var composite = renderer.portalCompositeMaterial;
                cmd.SetRenderTarget(mask, depth);
                for (int pass = 0; pass < 4; pass++) cmd.DrawMesh(portal, Matrix4x4.identity, composite, 0, pass);
                cmd.SetRenderTarget(mask);
                cmd.DrawProcedural(Matrix4x4.identity, renderer.portalBitset64DownsampleMat, 0, MeshTopology.Triangles, 3);
                cmd.SetRenderTarget(new RenderTargetIdentifier[] { color, outline }, depth);
                foreach (int pass in new[] { 2, 5, 6 }) cmd.DrawMesh(portal, Matrix4x4.identity, composite, 0, pass);
                cmd.SetRenderTarget(world, depth);
                cmd.DrawMesh(portal, Matrix4x4.identity, composite, 0, 4);
                cmd.DrawMesh(portal, Matrix4x4.identity, renderer.portalMaterial, 0, 0);
                Graphics.ExecuteCommandBuffer(cmd);
                Debug.Log($"[MacWarmup] 8-3 materials={count} seconds={Time.realtimeSinceStartupAsDouble-start:F3}");
            }
            catch (Exception error) { Debug.LogWarning("[MacWarmup] " + error.Message); }
            finally
            {
                foreach (var rt in targets) RenderTexture.ReleaseTemporary(rt);
                UnityEngine.Object.Destroy(portal);
            }
        }

        static int DrawIntro(CommandBuffer cmd, Scene scene)
        {
            var cube = Resources.GetBuiltinResource<Mesh>("Cube.fbx");
            var seen = new HashSet<string>();
            var materials = new List<Material>();
            // The first rooms are inactive until the player leaves the elevator.
            var intro = new Bounds(new Vector3(0, 27.5f, 370), new Vector3(96, 85, 240));
            foreach (var root in scene.GetRootGameObjects())
            {
                if (root.name != "Pre-Space") continue;
                foreach (var r in root.GetComponentsInChildren<Renderer>(true))
                {
                    if (!intro.Contains(r.transform.position)) continue;
                    var mesh = r is SkinnedMeshRenderer sk ? sk.sharedMesh :
                        r.TryGetComponent<MeshFilter>(out var filter) ? filter.sharedMesh : cube;
                    if (!mesh || mesh.subMeshCount == 0) continue;
                    r.GetSharedMaterials(materials);
                    foreach (var mat in materials)
                    {
                        if (!mat || !mat.shader || mat.passCount == 0) continue;
                        var name = mat.shader.name;
                        if (name != "ULTRAKILL/Master" && name != "Hidden/ULTRAKILL/ULTRAKILL-Stationary" &&
                            name != "Sprites/Default" && !name.StartsWith("ULTRAKILL/Legacy", StringComparison.Ordinal)) continue;
                        // The water scripts bind their buffers only when active.
                        if (mat.IsKeywordEnabled("CAUSTICS") || mat.IsKeywordEnabled("LIMBO_WATER_FADE")) continue;
                        if (seen.Add(name + "|" + string.Join(",", mat.shaderKeywords) + "|" + mesh.vertexAttributeCount))
                            cmd.DrawMesh(mesh, Matrix4x4.identity, mat, 0, 0);
                    }
                }
            }
            return seen.Count;
        }
    }
}
#endif
