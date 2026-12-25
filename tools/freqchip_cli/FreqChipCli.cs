using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Threading;
using FreqChip_Download;

internal static class Program
{
    private static readonly object OutLock = new object();
    private static readonly ManualResetEventSlim BootOkEvent = new ManualResetEventSlim(false);
    private static readonly TextWriter OutWriter =
        new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true };

    private static void Emit(string line)
    {
        lock (OutLock)
        {
            OutWriter.WriteLine(line);
            OutWriter.Flush();
        }
    }

    private static void Log(string message)
    {
        if (string.IsNullOrEmpty(message)) return;
        message = message.Replace("\r", " ").Replace("\n", " ");
        Emit("@@LOG " + message);
    }

    private static void Progress(string phase, int percent)
    {
        if (string.IsNullOrEmpty(phase)) phase = "Write";
        Emit("@@PROGRESS " + phase + " " + percent.ToString(CultureInfo.InvariantCulture));
    }

    private static void Result(bool ok, string message)
    {
        Emit("@@RESULT " + (ok ? "OK" : "FAIL") + (string.IsNullOrEmpty(message) ? "" : " " + message));
    }

    private static void OnUser(object sender, FrEventArgs e)
    {
        if (e == null) return;
        if (e.Text == "BootOK")
        {
            Log("芯片已进入 Boot 模式");
            BootOkEvent.Set();
            return;
        }
        int percent;
        if (int.TryParse(e.Data, out percent))
        {
            Progress(e.Text, percent);
        }
        else if (!string.IsNullOrEmpty(e.Data))
        {
            Log((e.Text ?? "") + " " + e.Data);
        }
    }

    private static Dictionary<string, string> ParseArgs(string[] args)
    {
        var map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        for (int i = 0; i < args.Length; i++)
        {
            string key = args[i];
            if (!key.StartsWith("--")) continue;
            key = key.Substring(2);
            if (key.Equals("help", StringComparison.OrdinalIgnoreCase))
            {
                map[key] = "1";
                continue;
            }
            string value = (i + 1 < args.Length) ? args[i + 1] : "";
            map[key] = value;
            i++;
        }
        return map;
    }

    private static string Get(Dictionary<string, string> map, string key, string defaultValue)
    {
        string value;
        return map.TryGetValue(key, out value) && !string.IsNullOrEmpty(value) ? value : defaultValue;
    }

    private static bool GetBool(Dictionary<string, string> map, string key, bool defaultValue)
    {
        string value;
        if (!map.TryGetValue(key, out value) || string.IsNullOrEmpty(value)) return defaultValue;
        value = value.Trim().ToLowerInvariant();
        return value == "1" || value == "true" || value == "yes" || value == "on";
    }

    private static int GetInt(Dictionary<string, string> map, string key, int defaultValue)
    {
        int value;
        string text;
        if (!map.TryGetValue(key, out text)) return defaultValue;
        return int.TryParse(text, NumberStyles.Integer, CultureInfo.InvariantCulture, out value) ? value : defaultValue;
    }

    private static string[] FlashOptionsFor(string chip)
    {
        if (chip == "509X") return new[] { "1MB", "2MB" };
        if (chip == "101X") return new[] { "1MB" };
        if (chip == "ExternFlash") return new[] { "bin size" };
        if (chip == "800X" || chip == "201X")
            return new[] { "256KB", "512KB", "1MB", "2MB", "4MB", "8MB", "16MB" };
        return new[] { "256KB", "512KB", "1MB" };
    }

    private static int CalcEraseSize(string chip, string flash)
    {
        string[] options = FlashOptionsFor(chip);
        int index = Array.IndexOf(options, flash);
        if (index < 0) index = options.Length > 1 ? 1 : 0;
        int size = 262144 * (1 << index);
        if (chip == "508X") size = 1048576;
        else if (chip == "509X") size = 1048576 * (index + 1);
        else if (chip == "101X") size = 1048576;
        else if (chip == "ExternFlash") size = 8388608;
        return size;
    }

    private static void PrintUsage()
    {
        Emit("Usage: FreqChipCli.exe --port COM23 --chip 8030 --flash 1MB --file firmware.bin [options]");
        Emit("Options:");
        Emit("  --baud 921600         update baud rate (default 921600)");
        Emit("  --debug-baud 115200   boot detect baud rate (default 115200)");
        Emit("  --all-erase true      erase whole selected flash before writing (default true)");
        Emit("  --crc true            verify CRC after writing (default true)");
        Emit("  --auto-reset true     reset chip after successful burn (default true)");
        Emit("  --detect-timeout 30   boot detect timeout in seconds (default 30)");
    }

    private static int Main(string[] args)
    {
        Dictionary<string, string> opts = ParseArgs(args);
        if (opts.ContainsKey("help"))
        {
            PrintUsage();
            return 0;
        }

        string port = Get(opts, "port", "");
        string chipInput = Get(opts, "chip", "8030");
        string flash = Get(opts, "flash", "1MB");
        string file = Get(opts, "file", "");
        int updateBaud = GetInt(opts, "baud", 921600);
        int debugBaud = GetInt(opts, "debug-baud", 115200);
        bool allErase = GetBool(opts, "all-erase", true);
        bool checkCrc = GetBool(opts, "crc", true);
        bool autoReset = GetBool(opts, "auto-reset", true);
        int detectTimeout = GetInt(opts, "detect-timeout", 30);

        if (string.IsNullOrEmpty(port) || string.IsNullOrEmpty(file))
        {
            Log("参数错误：必须指定 --port 和 --file");
            Result(false, "missing arguments");
            return 2;
        }
        if (!File.Exists(file))
        {
            Log("找不到固件文件：" + file);
            Result(false, "file not found");
            return 2;
        }

        // 原工具中 201X 实际使用 800X 的握手与烧录流程
        string chip = (chipInput == "201X") ? "800X" : chipInput;
        string[] allowedChips = { "801H", "800X", "801T", "508X", "509X", "101X", "8030", "ExternFlash" };
        if (Array.IndexOf(allowedChips, chip) < 0)
        {
            Log("不支持的芯片类型：" + chipInput);
            Result(false, "unsupported chip");
            return 2;
        }

        int eraseSize = allErase ? CalcEraseSize(chip, flash) : 0;
        Log(string.Format("串口 {0} / 芯片 {1} / Flash {2} / 擦除长度 {3} / 更新波特率 {4}",
            port, chipInput, flash, eraseSize, updateBaud));

        FrDownload sdk = null;
        try
        {
            sdk = new FrDownload(port, debugBaud, updateBaud);
            FrDownload.userHandler += OnUser;
            if (!sdk.ComPortOpen())
            {
                Log("无法打开串口 " + port + "（可能被其他程序占用）");
                Result(false, "open port failed");
                return 1;
            }
            Log("串口已打开，等待芯片进入 Boot 模式（请复位或上电芯片）...");

            sdk.DectectBootMode(true, chip);
            if (!BootOkEvent.Wait(detectTimeout * 1000))
            {
                Log("等待芯片进入 Boot 模式超时");
                Result(false, "boot detect timeout");
                return 1;
            }

            Log("开始擦除并写入固件...");
            if (!sdk.FrWriteFile(file, eraseSize))
            {
                try { sdk.FrChipReboot(); } catch { }
                Log("固件写入失败");
                Result(false, "write failed");
                return 1;
            }

            if (checkCrc)
            {
                Log("开始 CRC 校验...");
                bool crcOk = (chip == "508X")
                    ? sdk.FrCheckCRC32RamCode(file)
                    : sdk.FrCheckCRC32(file);
                if (!crcOk)
                {
                    Log("CRC 校验失败");
                    Result(false, "crc failed");
                    return 1;
                }
                Log("CRC 校验成功");
            }

            if (autoReset)
            {
                sdk.DisconnectRestart();
                Log("已发送芯片复位指令");
            }

            Log("烧录成功");
            Result(true, "");
            return 0;
        }
        catch (Exception ex)
        {
            Log("烧录异常：" + ex.Message);
            Result(false, "exception");
            return 1;
        }
        finally
        {
            FrDownload.userHandler -= OnUser;
            if (sdk != null)
            {
                try { sdk.DectectBootMode(false, ""); } catch { }
                try { sdk.ComPortClose(); } catch { }
            }
        }
    }
}
