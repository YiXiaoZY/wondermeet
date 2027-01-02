// WonderMeet amplifier playback agent (Windows, .NET Framework, C# 5).
//
// Plays one fixed folder through one named audio device and follows commands
// fetched from the platform. All connections are outbound, so this PC needs no
// open port. Audio never falls back to another output: when the device goes
// away, playback pauses and stays paused until someone presses play.
// Sound effects sit in a subfolder and play over the music, outside its queue.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using Microsoft.VisualBasic.FileIO;
using Windows.Devices.Enumeration;
using Windows.Media.Core;
using Windows.Media.Playback;
using Windows.Storage;
using Json = System.Collections.Generic.Dictionary<string, object>;

public class UserError : Exception { public UserError(string message) : base(message) { } }

static class Volume {
  [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class Enumerator { }
  [Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IEnumerator {
    [PreserveSig] int EnumAudioEndpoints(int flow, int mask, out IntPtr devices);
    [PreserveSig] int GetDefaultAudioEndpoint(int flow, int role, out IDevice device);
    [PreserveSig] int GetDevice([MarshalAs(UnmanagedType.LPWStr)] string id, out IDevice device);
  }
  [Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IDevice {
    [PreserveSig] int Activate(ref Guid iid, int context, IntPtr p, [MarshalAs(UnmanagedType.IUnknown)] out object o);
  }
  [Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IEndpointVolume {
    [PreserveSig] int Register(IntPtr n);
    [PreserveSig] int Unregister(IntPtr n);
    [PreserveSig] int GetChannelCount(out uint count);
    [PreserveSig] int SetLevel(float db, IntPtr c);
    [PreserveSig] int SetScalar(float level, IntPtr c);
    [PreserveSig] int GetLevel(out float db);
    [PreserveSig] int GetScalar(out float level);
  }
  static IEndpointVolume Open(string deviceId) {
    IDevice device; object o; Guid iid = typeof(IEndpointVolume).GUID;
    string id = Regex.Match(deviceId, @"\{0\.0\.0\.00000000\}\.\{[0-9a-fA-F-]+\}").Value;
    Marshal.ThrowExceptionForHR(((IEnumerator)new Enumerator()).GetDevice(id, out device));
    Marshal.ThrowExceptionForHR(device.Activate(ref iid, 23, IntPtr.Zero, out o));
    return (IEndpointVolume)o;
  }
  public static int Get(string deviceId) {
    float level; Marshal.ThrowExceptionForHR(Open(deviceId).GetScalar(out level));
    return (int)Math.Round(level * 100);
  }
  public static void Set(string deviceId, int percent) {
    Marshal.ThrowExceptionForHR(Open(deviceId).SetScalar(Math.Max(0, Math.Min(100, percent)) / 100f, IntPtr.Zero));
  }
}

class Player {
  static readonly string[] Extensions = { ".mp3", ".wav", ".flac", ".m4a", ".wma", ".aac" };
  [DllImport("shlwapi.dll", CharSet = CharSet.Unicode)] static extern int StrCmpLogicalW(string a, string b);
  [DllImport("kernel32.dll")] static extern uint SetThreadExecutionState(uint flags);

  readonly object gate = new object();
  readonly string folder, effectFolder, deviceName, modeFile;
  readonly Random random = new Random();
  readonly Dictionary<string, double?> durations = new Dictionary<string, double?>();
  List<FileInfo> files = new List<FileInfo>(), effects = new List<FileInfo>();
  DeviceInformation device;
  MediaPlayer media, effectMedia;
  string effect;
  string track, status = "stopped", mode = "loop", message = "";
  double resumeAt;

  public Player(string folder, string deviceName, string modeFile) {
    this.folder = folder; this.deviceName = deviceName; this.modeFile = modeFile;
    effectFolder = Path.Combine(folder, "音效");
    Directory.CreateDirectory(effectFolder);
    if (File.Exists(modeFile)) SetMode(File.ReadAllText(modeFile).Trim());
  }

  public static T Wait<T>(Windows.Foundation.IAsyncOperation<T> op) {
    while (op.Status == Windows.Foundation.AsyncStatus.Started) Thread.Sleep(10);
    return op.GetResults();
  }

  // Runs about once a second: device presence, folder contents, one new duration.
  public void Refresh() {
    DeviceInformation found = null;
    foreach (DeviceInformation d in Wait(DeviceInformation.FindAllAsync(DeviceClass.AudioRender)))
      if (d.IsEnabled && d.Name.IndexOf(deviceName, StringComparison.OrdinalIgnoreCase) >= 0) { found = d; break; }
    lock (gate) {
      if (found == null && device != null) {
        StopEffect();
        if (status == "playing") { Suspend(); message = "功放蓝牙已断开，音乐已自动暂停"; }
        else Suspend();
      } else if (found != null && device == null && message.StartsWith("功放蓝牙")) {
        message = status == "paused" ? "功放已重新连接，点播放继续" : "";
      }
      device = found;
      ListFiles();
    }
    string pending = null;
    lock (gate) {
      FileInfo f = files.Concat(effects).FirstOrDefault(x => !durations.ContainsKey(Key(x)));
      if (f != null) pending = f.FullName;
    }
    if (pending != null) {
      double? seconds = null;
      try { seconds = Wait(Wait(StorageFile.GetFileFromPathAsync(pending)).Properties.GetMusicPropertiesAsync()).Duration.TotalSeconds; }
      catch (Exception) { }
      lock (gate) { if (File.Exists(pending)) durations[Key(new FileInfo(pending))] = seconds > 0 ? seconds : null; }
    }
  }

  static string Key(FileInfo f) { return f.FullName + "|" + f.Length + "|" + f.LastWriteTimeUtc.Ticks; }

  void ListFiles() {
    try { files = AudioFiles(folder); }
    catch (IOException) { files = new List<FileInfo>(); message = "找不到音乐文件夹"; }
    try { effects = AudioFiles(effectFolder); }
    catch (IOException) { effects = new List<FileInfo>(); }
  }

  static List<FileInfo> AudioFiles(string path) {
    List<FileInfo> found = new DirectoryInfo(path).GetFiles().Where(f => Extensions.Contains(f.Extension.ToLowerInvariant())
      && !f.Name.StartsWith(".") && (f.Attributes & System.IO.FileAttributes.Hidden) == 0).ToList();
    found.Sort((a, b) => StrCmpLogicalW(a.Name, b.Name));
    return found;
  }

  List<Json> Describe(List<FileInfo> list) {
    return list.Select(f => { double? s; durations.TryGetValue(Key(f), out s);
      return new Json { { "name", f.Name }, { "size", f.Length }, { "duration", s } }; }).ToList();
  }

  public Json State() {
    lock (gate) {
      double length = 0;
      if (media != null) length = media.PlaybackSession.NaturalDuration.TotalSeconds;
      FileInfo current = files.FirstOrDefault(f => f.Name == track);
      double? known; if (length <= 0 && current != null && durations.TryGetValue(Key(current), out known)) length = known ?? 0;
      int? volume = null;
      if (device != null) try { volume = Volume.Get(device.Id); } catch (Exception) { }
      return new Json {
        { "version", "2" }, { "device", device != null ? device.Name : deviceName }, { "device_connected", device != null },
        { "status", status }, { "track", track }, { "position", Position() }, { "duration", Math.Max(0, length) },
        { "volume", volume }, { "mode", mode }, { "message", message },
        { "tracks", Describe(files) }, { "effect", effect }, { "effects", Describe(effects) }
      };
    }
  }

  double Position() {
    if (media == null) return resumeAt;
    double p = media.PlaybackSession.Position.TotalSeconds;
    return p > 0 ? p : resumeAt;
  }

  // Drop the audio session but remember where we were.
  void Suspend() {
    resumeAt = Position();
    Release();
    if (status == "playing") status = "paused";
  }

  void Release() {
    MediaPlayer old = media; media = null;
    if (old != null) old.Dispose();
  }

  void Start(string name, double at) {
    if (device == null) throw new UserError("功放蓝牙未连接，无法播放");
    string path = Path.Combine(folder, name);
    if (!File.Exists(path)) throw new UserError("歌曲文件不存在");
    Release();
    MediaPlayer p = new MediaPlayer();
    p.CommandManager.IsEnabled = false;
    p.AudioDevice = device;
    // Handlers hop threads so they never hold up a Dispose made under the lock.
    p.MediaOpened += (s, e) => ThreadPool.QueueUserWorkItem(_ => {
      lock (gate) if (media == s && at > 0) s.PlaybackSession.Position = TimeSpan.FromSeconds(at);
    });
    p.MediaEnded += (s, e) => ThreadPool.QueueUserWorkItem(_ => Ended(s));
    p.MediaFailed += (s, e) => ThreadPool.QueueUserWorkItem(_ => Failed(s, e.Error.ToString()));
    p.Source = MediaSource.CreateFromUri(new Uri(path));
    media = p; track = name; resumeAt = at; status = "playing"; message = "";
    p.Play();
  }

  // The flag belongs to the calling thread, so only the refresh thread sets it.
  public void KeepAwake() { lock (gate) SetThreadExecutionState(status == "playing" ? 0x80000001 : 0x80000000); }

  void StartEffect(string name) {
    if (device == null) throw new UserError("功放蓝牙未连接，无法播放");
    string path = Inside(name, "effect");
    if (!File.Exists(path)) throw new UserError("音效文件不存在");
    StopEffect();
    MediaPlayer p = new MediaPlayer();
    p.CommandManager.IsEnabled = false;
    p.AudioDevice = device;
    p.MediaEnded += (s, e) => ThreadPool.QueueUserWorkItem(_ => EffectDone(s, null));
    p.MediaFailed += (s, e) => ThreadPool.QueueUserWorkItem(_ => EffectDone(s, e.Error.ToString()));
    p.Source = MediaSource.CreateFromUri(new Uri(path));
    effectMedia = p; effect = name;
    p.Play();
  }

  void StopEffect() {
    MediaPlayer old = effectMedia; effectMedia = null; effect = null;
    if (old != null) old.Dispose();
  }

  void EffectDone(MediaPlayer sender, string error) {
    lock (gate) {
      if (effectMedia != sender) return;
      StopEffect();
      if (error != null) { Program.Log("effect failed: " + error); message = "音效播放失败，文件可能已损坏"; }
    }
  }

  void Ended(MediaPlayer sender) {
    lock (gate) {
      if (media != sender) return;
      string next = mode == "one" ? track : Neighbour(1, mode != "order");
      if (next == null) { Stop(); return; }
      try { Start(next, 0); } catch (UserError e) { Stop(); message = e.Message; }
    }
  }

  void Failed(MediaPlayer sender, string error) {
    lock (gate) {
      if (media != sender) return;
      Program.Log("media failed: " + error);
      Suspend(); message = "播放失败，文件可能已损坏或功放断开";
    }
  }

  string Neighbour(int step, bool wrap) {
    if (files.Count == 0) return null;
    int i = files.FindIndex(f => f.Name == track);
    if (mode == "shuffle" && files.Count > 1) {
      int pick = random.Next(files.Count - (i >= 0 ? 1 : 0));
      return files[i >= 0 && pick >= i ? pick + 1 : pick].Name;
    }
    if (i < 0) return files[0].Name;
    int n = i + step;
    if (!wrap && (n < 0 || n >= files.Count)) return null;
    return files[(n + files.Count) % files.Count].Name;
  }

  void Stop() { Release(); status = "stopped"; resumeAt = 0; }

  void SetMode(string value) {
    if (new[] { "order", "loop", "one", "shuffle" }.Contains(value)) mode = value;
  }

  public void Run(string action, Json c) {
    lock (gate) {
      object o; string name = c.TryGetValue("track", out o) ? o as string : null, kind = Kind(c);
      switch (action) {
        case "play":
          if (name != null) Start(name, 0);
          else if (status == "playing") break;
          else if (media != null && status == "paused") { media.Play(); status = "playing"; message = ""; }
          else {
            string first = track != null && files.Any(f => f.Name == track) ? track : files.Select(f => f.Name).FirstOrDefault();
            if (first == null) throw new UserError("音乐文件夹里还没有歌曲");
            Start(first, first == track ? resumeAt : 0);
          }
          break;
        case "pause":
          if (media != null && status == "playing") { media.Pause(); status = "paused"; }
          break;
        case "effect": StartEffect(name); break;
        case "effect_stop": StopEffect(); break;
        case "stop": Stop(); message = ""; break;
        case "next": case "previous":
          string target = Neighbour(action == "next" ? 1 : -1, true);
          if (target == null) throw new UserError("音乐文件夹里还没有歌曲");
          Start(target, 0);
          break;
        case "seek":
          double at = Convert.ToDouble(c["position"]);
          if (track == null) throw new UserError("还没有选择歌曲");
          if (media != null) {
            double end = media.PlaybackSession.NaturalDuration.TotalSeconds;
            media.PlaybackSession.Position = TimeSpan.FromSeconds(end > 1 ? Math.Min(at, end - 0.5) : at);
          }
          resumeAt = at;
          break;
        case "volume":
          if (device == null) throw new UserError("功放蓝牙未连接，无法调节音量");
          Volume.Set(device.Id, Convert.ToInt32(c["volume"]));
          break;
        case "mode": SetMode((string)c["mode"]); File.WriteAllText(modeFile, mode); break;
        case "delete":
          string path = Inside(name, kind);
          if (!File.Exists(path)) throw new UserError("文件不存在");
          if (kind == "effect") { if (name == effect) StopEffect(); }
          else if (name == track) { Stop(); track = null; message = ""; }
          for (int i = 0; ; i++) {
            try { FileSystem.DeleteFile(path, UIOption.OnlyErrorDialogs, RecycleOption.SendToRecycleBin); break; }
            catch (IOException) { if (i == 10) throw new UserError("文件正在使用，删除失败"); Thread.Sleep(100); }
          }
          ListFiles();
          break;
        default: throw new UserError("不支持的操作：" + action);
      }
    }
  }

  public static string Kind(Json c) { object o; return c.TryGetValue("kind", out o) && (o as string) == "effect" ? "effect" : "music"; }

  public string Inside(string name, string kind) {
    if (string.IsNullOrEmpty(name) || Path.GetFileName(name) != name || name.StartsWith(".")
        || !Extensions.Contains(Path.GetExtension(name).ToLowerInvariant())) throw new UserError("文件名无效");
    return Path.Combine(kind == "effect" ? effectFolder : folder, name);
  }

  public void Added() { lock (gate) ListFiles(); }
}

static class Program {
  static readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024 };
  static readonly string home = AppDomain.CurrentDomain.BaseDirectory;
  static readonly List<Json> results = new List<Json>();
  static string server, token;
  static Player player;

  public static void Log(string text) {
    try {
      string path = Path.Combine(home, "agent.log");
      if (File.Exists(path) && new FileInfo(path).Length > 1000000) { File.Delete(path + ".old"); File.Move(path, path + ".old"); }
      File.AppendAllText(path, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss ") + text + Environment.NewLine, Encoding.UTF8);
    } catch (IOException) { }
  }

  static HttpWebRequest Request(string path, int timeout) {
    HttpWebRequest r = (HttpWebRequest)WebRequest.Create(server + "/api/v1/music/agent/" + path);
    r.Proxy = null; r.Timeout = timeout; r.ReadWriteTimeout = timeout; r.AllowAutoRedirect = false;
    r.Headers["X-Music-Token"] = token;
    return r;
  }

  static object[] Sync() {
    List<Json> sent; lock (results) sent = results.ToList();
    byte[] body = Encoding.UTF8.GetBytes(json.Serialize(new Json { { "state", player.State() }, { "results", sent } }));
    HttpWebRequest r = Request("sync", 8000);
    r.Method = "POST"; r.ContentType = "application/json"; r.ContentLength = body.Length;
    r.ServicePoint.Expect100Continue = false;
    using (Stream s = r.GetRequestStream()) s.Write(body, 0, body.Length);
    using (WebResponse response = r.GetResponse())
    using (StreamReader reader = new StreamReader(response.GetResponseStream(), Encoding.UTF8)) {
      Json reply = json.Deserialize<Json>(reader.ReadToEnd());
      lock (results) results.RemoveAll(sent.Contains);
      System.Collections.IEnumerable commands = reply["commands"] as System.Collections.IEnumerable;
      return commands.Cast<object>().ToArray();
    }
  }

  static void Download(Json c) {
    string target = player.Inside((string)c["track"], Player.Kind(c)), part = target + "." + (string)c["upload_id"] + ".part";
    if (File.Exists(target)) throw new UserError("已有同名文件");
    try {
      using (WebResponse response = Request("uploads/" + (string)c["upload_id"], 30000).GetResponse())
      using (Stream from = response.GetResponseStream())
      using (FileStream to = File.Create(part)) from.CopyTo(to);
      if (new FileInfo(part).Length != Convert.ToInt64(c["size"])) throw new UserError("文件传输不完整，请重试");
      File.Move(part, target);
    } finally { File.Delete(part); }
    player.Added();
  }

  static void Execute(Json c) {
    string id = (string)c["id"], action = (string)c["action"], error = "";
    try { if (action == "download") Download(c); else player.Run(action, c); }
    catch (UserError e) { error = e.Message; }
    catch (Exception e) { Log(action + " failed: " + e); error = "功放电脑执行失败：" + e.GetType().Name; }
    lock (results) results.Add(new Json { { "id", id }, { "ok", error == "" }, { "error", error } });
  }

  static int Main() {
    bool first;
    using (Mutex mutex = new Mutex(true, "Local\\WonderMeetMusicAgent", out first)) {
      if (!first) return 2;
      try {
        Json config = json.Deserialize<Json>(File.ReadAllText(Path.Combine(home, "config.json"), Encoding.UTF8));
        server = ((string)config["server"]).TrimEnd('/');
        token = File.ReadAllText(Path.Combine(home, "token.txt")).Trim();
        player = new Player((string)config["folder"], (string)config["device"], Path.Combine(home, "mode.txt"));
      } catch (Exception e) { Log("startup failed: " + e.Message); return 1; }
      Log("started");
      new Thread(() => {
        while (true) {
          try { player.Refresh(); player.KeepAwake(); } catch (Exception e) { Log("refresh failed: " + e.Message); }
          Thread.Sleep(1000);
        }
      }) { IsBackground = true }.Start();
      bool online = false; string lastError = "";
      while (true) {
        try {
          foreach (object item in Sync()) {
            Json command = (Json)item;
            // Downloads may take a while; everything else is quick and must stay in order.
            if ((string)command["action"] == "download") ThreadPool.QueueUserWorkItem(_ => Execute(command));
            else Execute(command);
          }
          if (!online) { Log("connected to " + server); online = true; lastError = ""; }
        } catch (Exception e) {
          if (e.Message != lastError) { Log("sync failed: " + e.Message); lastError = e.Message; }
          online = false; Thread.Sleep(2000);
        }
      }
    }
  }
}
