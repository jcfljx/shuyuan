// Single-file setup wrapper. Changes TEMP/TMP only for its child process.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Windows.Forms;

internal static partial class SetupBootstrap
{
    private static string sessionDir;
    private static string sessionBase;

    [STAThread]
    private static int Main(string[] args)
    {
        bool silent = false;
        foreach (string arg in args)
            if (arg.Equals("/VERYSILENT", StringComparison.OrdinalIgnoreCase) ||
                arg.Equals("/SILENT", StringComparison.OrdinalIgnoreCase)) silent = true;
        try
        {
            string sourceDir = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
            var candidates = new List<string>();
            foreach (string variable in new[] { "TEMP", "TMP" })
            {
                string value = Environment.GetEnvironmentVariable(variable);
                if (!String.IsNullOrWhiteSpace(value)) candidates.Add(value);
            }
            candidates.Add(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                        "LegadoBookSourceGenerator", "InstallerTemp"));
            candidates.Add(Path.Combine(sourceDir, ".installer-temp"));
            foreach (string candidate in candidates)
            {
                string attempt = null;
                try
                {
                    string fullBase = Path.GetFullPath(candidate);
                    attempt = Path.Combine(fullBase, "legado-setup-" + Guid.NewGuid().ToString("N"));
                    Directory.CreateDirectory(attempt);
                    string probe = Path.Combine(attempt, "write-test");
                    File.WriteAllText(probe, "ok");
                    File.Delete(probe);
                    sessionDir = attempt;
                    sessionBase = fullBase;
                    break;
                }
                catch (Exception error)
                {
                    if (!(error is IOException) && !(error is UnauthorizedAccessException)) throw;
                    // Do not change ACLs, global environment settings, or any existing directory.
                }
            }
            if (sessionDir == null)
                throw new IOException("找不到可写的安装临时目录。请把安装包放到你能写入的文件夹后重试。");

            string payload = Path.Combine(sessionDir, "setup.exe");
            using (Stream resource = Assembly.GetExecutingAssembly().GetManifestResourceStream("InstallerPayload"))
            using (FileStream output = new FileStream(payload, FileMode.CreateNew, FileAccess.Write))
            {
                if (resource == null) throw new IOException("安装包内容缺失，请重新获取文件。");
                resource.CopyTo(output);
            }
            string digest;
            using (SHA256 sha = SHA256.Create())
            using (FileStream input = File.OpenRead(payload))
                digest = BitConverter.ToString(sha.ComputeHash(input)).Replace("-", "").ToLowerInvariant();
            if (!String.Equals(digest, ExpectedSha256, StringComparison.Ordinal))
                throw new IOException("安装包内容校验失败，请重新获取文件。");

            var command = new StringBuilder();
            foreach (string arg in args)
            {
                if (command.Length > 0) command.Append(' ');
                command.Append(Quote(arg));
            }
            var start = new ProcessStartInfo(payload, command.ToString());
            start.UseShellExecute = false;
            start.WorkingDirectory = sessionDir;
            start.EnvironmentVariables["TEMP"] = sessionDir;
            start.EnvironmentVariables["TMP"] = sessionDir;
            start.EnvironmentVariables["LEGADO_INSTALLER_SOURCE_DIR"] = sourceDir;
            using (Process child = Process.Start(start))
            {
                child.WaitForExit();
                return child.ExitCode;
            }
        }
        catch (Exception error)
        {
            if (!silent) MessageBox.Show("安装无法启动：" + error.Message, "智能书源生成器安装", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        finally
        {
            // Delete only the private random session created by this invocation.
            if (sessionDir != null && sessionBase != null &&
                String.Equals(Path.GetDirectoryName(sessionDir), sessionBase, StringComparison.OrdinalIgnoreCase) &&
                Path.GetFileName(sessionDir).StartsWith("legado-setup-", StringComparison.Ordinal))
            {
                try { Directory.Delete(sessionDir, true); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
        }
    }

    private static string Quote(string value)
    {
        var result = new StringBuilder("\"");
        int slashes = 0;
        foreach (char character in value)
        {
            if (character == '\\') { slashes++; continue; }
            if (character == '"') result.Append('\\', slashes * 2 + 1).Append('"');
            else result.Append('\\', slashes).Append(character);
            slashes = 0;
        }
        result.Append('\\', slashes * 2).Append('"');
        return result.ToString();
    }
}
