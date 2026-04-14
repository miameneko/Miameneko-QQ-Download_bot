import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import os
import sys
import threading
import re
import json
import base64
from nonebot import on_message, on_startswith, on_command
from nonebot.adapters.onebot.v11 import Message, MessageEvent, GroupMessageEvent, PrivateMessageEvent
import nonebot
import asyncio
import subprocess
import tempfile
import requests

# 支持的平台关键词
PLATFORM_KEYWORDS = ['bilibili', 'b23.tv', '小红书', 'youtube', 'youtu.be', 'X.com', 'twitter.com', 'x.com']

# YouTube 相关域名，这些链接直接使用 yt-dlp 下载（you-get 对 YouTube 支持差）
YOUTUBE_DOMAINS = ['youtube.com', 'youtu.be', 'm.youtube.com']

def get_system_proxy():
    """自动检测代理设置，返回 yt-dlp 可用的代理 URL 或 None
    
    优先级：
    1. 环境变量（HTTPS_PROXY / ALL_PROXY）
    2. Windows 注册表系统代理（转为 socks5，因为 Clash HTTP 代理对 HTTPS 站点不稳定）
    3. 自动检测常见代理端口（7890=Clash, 1080=SS 等）
    """
    # 1. 检查环境变量
    for env_var in ['HTTPS_PROXY', 'HTTP_PROXY', 'ALL_PROXY']:
        val = os.environ.get(env_var) or os.environ.get(env_var.lower())
        if val:
            return val
    
    # 2. Windows 注册表系统代理
    reg_proxy = None
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Internet Settings")
        proxy_enable, _ = winreg.QueryValueEx(key, "ProxyEnable")
        if proxy_enable:
            proxy_server, _ = winreg.QueryValueEx(key, "ProxyServer")
            winreg.CloseKey(key)
            if proxy_server:
                if not proxy_server.startswith(("http", "socks")):
                    proxy_server = f"http://{proxy_server}"
                reg_proxy = proxy_server
        else:
            winreg.CloseKey(key)
    except Exception:
        pass
    
    # 3. 自动检测常见代理端口
    import socket
    proxy_candidates = [
        (7890, "socks5://127.0.0.1:7890"),   # Clash 混合端口（SOCKS5 更稳定）
        (7891, "socks5://127.0.0.1:7891"),   # Clash SOCKS 端口
        (1080, "socks5://127.0.0.1:1080"),   # Shadowsocks 默认
        (10808, "socks5://127.0.0.1:10808"), # V2Ray SOCKS
        (10809, "http://127.0.0.1:10809"),   # V2Ray HTTP
    ]
    detected_proxy = None
    for port, proxy_url in proxy_candidates:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(1)
            result = sock.connect_ex(('127.0.0.1', port))
            sock.close()
            if result == 0:
                print(f"检测到代理端口开放: {port} -> {proxy_url}")
                detected_proxy = proxy_url
                break
        except Exception:
            continue
    
    # 优先用端口检测到的 socks5（对 HTTPS 站点更稳定），回退注册表代理
    return detected_proxy or reg_proxy

def is_youtube_url(url):
    """判断是否为 YouTube 链接"""
    return any(domain in url for domain in YOUTUBE_DOMAINS)

def resolve_short_url(url):
    """解析短链接（如 b23.tv、youtu.be），返回真实URL"""
    try:
        if 'b23.tv' in url:
            print(f"检测到b23.tv短链接，正在解析: {url}")
            resp = requests.head(url, allow_redirects=True, timeout=10,
                                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"})
            resolved = resp.url
            print(f"短链接解析结果: {resolved}")
            return resolved
        elif 'youtu.be' in url:
            print(f"检测到youtu.be短链接，正在解析: {url}")
            resp = requests.head(url, allow_redirects=True, timeout=10,
                                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"})
            resolved = resp.url
            print(f"短链接解析结果: {resolved}")
            return resolved
    except Exception as e:
        print(f"短链接解析失败: {e}")
    return url

# 视频下载函数
def download_video(url, output_dir):
    try:
        # 确保输出目录存在
        if not os.path.exists(output_dir):
            os.makedirs(output_dir)
        
        # 标准化路径
        output_dir = os.path.normpath(output_dir)
        
        # YouTube 链接直接使用 yt-dlp（you-get 对 YouTube 支持差）
        if is_youtube_url(url):
            print(f"检测到YouTube链接，直接使用yt-dlp下载: {url}")
            return download_with_yt_dlp(url, output_dir)
        
        # 构建命令
        cmd = [sys.executable, "-m", "you_get", "--no-caption", "-o", output_dir]
        
        # 只有在下载bilibili视频时才使用cookies文件
        if 'bilibili' in url:
            # 检查是否存在cookies文件
            cookies_file = os.path.join(os.path.dirname(__file__), "cookies.txt")
            if os.path.exists(cookies_file):
                # 检查cookies文件格式
                try:
                    with open(cookies_file, 'r', encoding='utf-8', errors='replace') as f:
                        content = f.read()
                        # 如果是JSON格式，转换为Netscape格式
                        if content.strip().startswith('[') and content.strip().endswith(']'):
                            import json
                            import tempfile
                            # 读取JSON格式的cookies
                            cookies = json.loads(content)
                            # 创建临时文件保存Netscape格式的cookies
                            netscape_cookies_file = os.path.join(tempfile.gettempdir(), "bilibili_cookies_netscape.txt")
                            with open(netscape_cookies_file, 'w', encoding='utf-8', errors='replace') as f:
                                f.write("# Netscape HTTP Cookie File\n")
                                f.write("# This is a generated file!  Do not edit.\n")
                                for cookie in cookies:
                                    domain = cookie.get("domain", ".bilibili.com")
                                    domain_specified = "TRUE" if domain.startswith(".") else "FALSE"
                                    path = cookie.get("path", "/")
                                    secure = "TRUE" if cookie.get("secure", False) else "FALSE"
                                    expires = str(int(cookie.get("expirationDate", 0))) if cookie.get("expirationDate") else "0"
                                    name = cookie.get("name", "")
                                    value = cookie.get("value", "")
                                    if name and value:
                                        f.write(f"{domain}\t{domain_specified}\t{path}\t{secure}\t{expires}\t{name}\t{value}\n")
                            cmd.extend(["--cookies", netscape_cookies_file])
                        else:
                            cmd.extend(["--cookies", cookies_file])
                except Exception as e:
                    print(f"处理cookies文件失败: {e}")
        else:
            print("非bilibili视频，不使用cookies文件")
        
        cmd.append(url)
        
        # 记录下载前已有的文件，用于区分新旧文件
        existing_files_before = set(os.listdir(output_dir)) if os.path.exists(output_dir) else set()
        
        result = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace')
        
        # 无论返回码如何，都检查是否有视频文件被下载（只匹配新增的文件）
        files = os.listdir(output_dir)
        video_files = [f for f in files if f.endswith(('.mp4', '.flv', '.avi', '.mkv')) and f not in existing_files_before]
        
        # 检查是否有分开的视频和音频文件（如 [00].mp4 和 [01].mp4，只匹配新增文件）
        split_files = [f for f in files if '[' in f and ']' in f and f.endswith('.mp4') and f not in existing_files_before]
        
        if split_files and len(split_files) >= 2:
            # 尝试合并文件
            print("检测到分开的视频和音频文件，尝试合并...")
            
            # 构建合并命令
            import re
            # 提取基础文件名（去掉 [00].mp4 部分）
            base_name = re.sub(r'\\[\\d+\\]\\.mp4$', '', split_files[0])
            output_file = os.path.join(output_dir, f"{base_name}.mp4")
            
            # 首先检查文件是否存在
            print(f"检查文件存在性: {split_files}")
            existing_files = []
            for f in split_files:
                file_path = os.path.join(output_dir, f)
                if os.path.exists(file_path):
                    existing_files.append(f)
                    print(f"文件存在: {file_path}")
                else:
                    print(f"文件不存在: {file_path}")
            
            if len(existing_files) >= 2:
                # 使用ffmpeg合并（如果可用）
                try:
                    # 排序文件，确保 [00] 是视频，[01] 是音频
                    existing_files.sort()
                    video_file = os.path.join(output_dir, existing_files[0])
                    audio_file = os.path.join(output_dir, existing_files[1])
                    
                    # 使用项目内置的ffmpeg
                    print("使用项目内置的ffmpeg...")
                    ffmpeg_path = os.path.join(os.path.dirname(__file__), "ffmpeg", "bin", "ffmpeg.exe")
                    # 标准化路径
                    ffmpeg_path = os.path.normpath(ffmpeg_path)
                    print(f"ffmpeg路径: {ffmpeg_path}")
                    
                    if os.path.exists(ffmpeg_path):
                        print("内置ffmpeg存在，开始合并...")
                        # 构建ffmpeg命令，使用绝对路径
                        ffmpeg_cmd = [ffmpeg_path, "-i", video_file, "-i", audio_file, "-c:v", "copy", "-c:a", "copy", output_file]
                        print(f"执行合并命令: {' '.join(ffmpeg_cmd)}")
                        
                        # 执行合并
                        ffmpeg_result = subprocess.run(ffmpeg_cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
                        if ffmpeg_result.returncode == 0:
                            print(f"合并成功: {output_file}")
                            # 删除临时文件
                            for f in existing_files:
                                os.remove(os.path.join(output_dir, f))
                                print(f"删除临时文件: {f}")
                            return output_file
                        else:
                            print(f"ffmpeg合并失败: {ffmpeg_result.stderr}")
                            # 尝试使用you-get的合并功能
                            print("尝试使用you-get的合并功能...")
                            merge_cmd = [sys.executable, "-m", "you_get", "--no-caption", "-o", output_dir, "--merge", url]
                            merge_result = subprocess.run(merge_cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
                            if merge_result.returncode == 0:
                                # 查找合并后的文件
                                merged_files = [f for f in os.listdir(output_dir) if f.endswith('.mp4') and '[' not in f]
                                if merged_files:
                                    merged_files.sort(key=lambda x: os.path.getmtime(os.path.join(output_dir, x)), reverse=True)
                                    merged_file = os.path.join(output_dir, merged_files[0])
                                    print(f"you-get合并成功: {merged_file}")
                                    return merged_file
                                else:
                                    print("合并后未找到视频文件")
                                    # 即使合并失败，也返回第一个视频文件
                                    print("合并失败，返回第一个视频文件")
                                    return os.path.join(output_dir, existing_files[0])
                            else:
                                print(f"you-get合并失败: {merge_result.stderr}")
                                # 即使合并失败，也返回第一个视频文件
                                print("合并失败，返回第一个视频文件")
                                return os.path.join(output_dir, existing_files[0])
                    else:
                        print("内置ffmpeg不存在，尝试使用系统ffmpeg...")
                        # 尝试使用系统ffmpeg
                        try:
                            ffmpeg_check = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, timeout=10)
                            if ffmpeg_check.returncode == 0:
                                print("系统ffmpeg可用，开始合并...")
                                ffmpeg_cmd = ["ffmpeg", "-i", video_file, "-i", audio_file, "-c:v", "copy", "-c:a", "copy", output_file]
                                print(f"执行合并命令: {' '.join(ffmpeg_cmd)}")
                                ffmpeg_result = subprocess.run(ffmpeg_cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
                                if ffmpeg_result.returncode == 0:
                                    print(f"合并成功: {output_file}")
                                    for f in existing_files:
                                        os.remove(os.path.join(output_dir, f))
                                        print(f"删除临时文件: {f}")
                                    return output_file
                                else:
                                    print(f"系统ffmpeg合并失败: {ffmpeg_result.stderr}")
                                    # 尝试使用you-get的合并功能
                                    print("尝试使用you-get的合并功能...")
                                    merge_cmd = [sys.executable, "-m", "you_get", "--no-caption", "-o", output_dir, "--merge", url]
                                    merge_result = subprocess.run(merge_cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
                                    if merge_result.returncode == 0:
                                        # 查找合并后的文件
                                        merged_files = [f for f in os.listdir(output_dir) if f.endswith('.mp4') and '[' not in f]
                                        if merged_files:
                                            merged_files.sort(key=lambda x: os.path.getmtime(os.path.join(output_dir, x)), reverse=True)
                                            merged_file = os.path.join(output_dir, merged_files[0])
                                            print(f"you-get合并成功: {merged_file}")
                                            return merged_file
                                        else:
                                            print("合并后未找到视频文件")
                                            # 即使合并失败，也返回第一个视频文件
                                            print("合并失败，返回第一个视频文件")
                                            return os.path.join(output_dir, existing_files[0])
                                    else:
                                        print(f"you-get合并失败: {merge_result.stderr}")
                                        # 即使合并失败，也返回第一个视频文件
                                        print("合并失败，返回第一个视频文件")
                                        return os.path.join(output_dir, existing_files[0])
                            else:
                                print("系统ffmpeg不可用，尝试使用you-get的合并功能...")
                                merge_cmd = [sys.executable, "-m", "you_get", "--no-caption", "-o", output_dir, "--merge", url]
                                merge_result = subprocess.run(merge_cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
                                if merge_result.returncode == 0:
                                    # 查找合并后的文件
                                    merged_files = [f for f in os.listdir(output_dir) if f.endswith('.mp4') and '[' not in f]
                                    if merged_files:
                                        merged_files.sort(key=lambda x: os.path.getmtime(os.path.join(output_dir, x)), reverse=True)
                                        merged_file = os.path.join(output_dir, merged_files[0])
                                        print(f"you-get合并成功: {merged_file}")
                                        return merged_file
                                    else:
                                        print("合并后未找到视频文件")
                                        # 即使合并失败，也返回第一个视频文件
                                        print("合并失败，返回第一个视频文件")
                                        return os.path.join(output_dir, existing_files[0])
                                else:
                                    print(f"you-get合并失败: {merge_result.stderr}")
                                    # 即使合并失败，也返回第一个视频文件
                                    print("合并失败，返回第一个视频文件")
                                    return os.path.join(output_dir, existing_files[0])
                        except Exception as e:
                            print(f"系统ffmpeg检查失败: {e}")
                            # 尝试使用you-get的合并功能
                            print("尝试使用you-get的合并功能...")
                            merge_cmd = [sys.executable, "-m", "you_get", "--no-caption", "-o", output_dir, "--merge", url]
                            merge_result = subprocess.run(merge_cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
                            if merge_result.returncode == 0:
                                # 查找合并后的文件
                                merged_files = [f for f in os.listdir(output_dir) if f.endswith('.mp4') and '[' not in f]
                                if merged_files:
                                    merged_files.sort(key=lambda x: os.path.getmtime(os.path.join(output_dir, x)), reverse=True)
                                    merged_file = os.path.join(output_dir, merged_files[0])
                                    print(f"you-get合并成功: {merged_file}")
                                    return merged_file
                                else:
                                    print("合并后未找到视频文件")
                                    # 即使合并失败，也返回第一个视频文件
                                    print("合并失败，返回第一个视频文件")
                                    return os.path.join(output_dir, existing_files[0])
                            else:
                                print(f"you-get合并失败: {merge_result.stderr}")
                                # 即使合并失败，也返回第一个视频文件
                                print("合并失败，返回第一个视频文件")
                                return os.path.join(output_dir, existing_files[0])
                except Exception as e:
                    print(f"合并失败: {e}")
                    # 即使合并失败，也返回第一个视频文件
                    print("合并失败，返回第一个视频文件")
                    return os.path.join(output_dir, existing_files[0])
            else:
                print("可用文件不足，无法合并")
                # 返回第一个视频文件（如果有）
                if existing_files:
                    print("返回第一个视频文件")
                    return os.path.join(output_dir, existing_files[0])
                else:
                    print("没有找到可用的视频文件")
                    return None
        elif video_files:
            # 按修改时间排序，取最新的视频文件
            video_files.sort(key=lambda x: os.path.getmtime(os.path.join(output_dir, x)), reverse=True)
            return os.path.join(output_dir, video_files[0])
        else:
            # you-get下载失败，尝试使用yt-dlp
            print("you-get下载失败，尝试使用yt-dlp...")
            return download_with_yt_dlp(url, output_dir)
    except Exception as e:
        print(f"下载失败: {e}")
        return None

def get_youtube_cookies_path():
    """获取 YouTube cookies 文件路径，检查文件是否包含有效 cookie 数据（非注释非空行）"""
    cookies_file = os.path.join(os.path.dirname(__file__), "youtube_cookies.txt")
    if os.path.exists(cookies_file):
        try:
            with open(cookies_file, 'r', encoding='utf-8', errors='replace') as f:
                for line in f:
                    line = line.strip()
                    # 跳过空行和注释行
                    if not line or line.startswith('#'):
                        continue
                    # 找到至少一行有效数据
                    return cookies_file
            print("YouTube cookies 文件存在但无有效数据（仅有注释/空行）")
        except Exception as e:
            print(f"读取 YouTube cookies 文件失败: {e}")
    return None

def auto_extract_youtube_cookies():
    """自动从 Edge/Chrome 浏览器提取 YouTube cookies
    
    优先使用 CDP (Chrome DevTools Protocol) 方式，
    因为新版浏览器使用 v20 Application-Bound Encryption，DPAPI/AES-GCM 无法解密。
    CDP 方式直接从浏览器进程获取已解密的 cookies，绕过所有加密问题。
    
    返回值:
        str: Netscape 格式 cookies 文件路径
        str "BROWSER:xxx": 标记（用于 --cookies-from-browser）
        None: 提取失败
    """
    import tempfile
    import shutil
    
    # ===== 方式1: CDP 协议（最可靠，绕过所有加密） =====
    cdp_result = _extract_cookies_via_cdp()
    if cdp_result:
        return cdp_result
    
    # ===== 方式2: 直接读取 SQLite 数据库（旧版浏览器可能有效） =====
    db_result = _extract_cookies_from_sqlite()
    if db_result:
        return db_result
    
    return None

def _extract_cookies_via_cdp(port=9222):
    """通过 CDP 协议从运行中的浏览器获取 YouTube cookies
    
    优先级：
    1. 已运行的带 CDP 调试端口的浏览器（9222/9223/9224）
    2. 便携版 Chrome（带 CDP 启动）
    3. 系统 Edge/Chrome（带 CDP 启动）
    
    返回 Netscape 格式 cookies 文件路径，失败返回 None。
    """
    import tempfile
    import time
    
    def try_cdp_connection(p):
        """尝试连接 CDP 端口并获取 cookies"""
        try:
            import requests as req
            resp = req.get(f'http://localhost:{p}/json', timeout=3)
            tabs = resp.json()
            print(f"CDP 端口 {p} 已连接，发现 {len(tabs)} 个标签页")
            
            # 找到 YouTube 标签或用第一个标签
            ws_url = None
            for tab in tabs:
                if 'youtube.com' in tab.get('url', ''):
                    ws_url = tab.get('webSocketDebuggerUrl')
                    break
            if not ws_url and tabs:
                ws_url = tabs[0].get('webSocketDebuggerUrl')
            
            if not ws_url:
                print("CDP: 未找到 WebSocket URL")
                return None
            
            # 通过 WebSocket 获取 cookies
            try:
                import websocket
            except ImportError:
                print("CDP: 缺少 websocket-client 库，跳过")
                return None
            
            ws = websocket.create_connection(ws_url)
            cmd = {"id": 1, "method": "Network.getAllCookies", "params": {}}
            ws.send(json.dumps(cmd))
            result = json.loads(ws.recv())
            ws.close()
            
            cookies = result.get('result', {}).get('cookies', [])
            print(f"CDP: 获取了 {len(cookies)} 条 cookies")
            
            # 过滤 YouTube cookies
            yt_cookies = [c for c in cookies if 'youtube.com' in c.get('domain', '')]
            print(f"CDP: 其中 YouTube cookies {len(yt_cookies)} 条")
            
            if not yt_cookies:
                print("CDP: 未获取到 YouTube cookies")
                return None
            
            # 写入 Netscape 格式文件
            netscape_file = os.path.join(tempfile.gettempdir(), "youtube_cookies_cdp.txt")
            with open(netscape_file, 'w', encoding='utf-8') as f:
                f.write("# Netscape HTTP Cookie File\n")
                f.write("# Auto-extracted via CDP. Do not edit.\n")
                for c in yt_cookies:
                    domain = c.get('domain', '')
                    path = c.get('path', '/')
                    secure = "TRUE" if c.get('secure', False) else "FALSE"
                    expires = int(c.get('expires', 0))
                    if expires < 0:
                        expires = 0
                    name = c.get('name', '')
                    value = c.get('value', '')
                    f.write(f"{domain}\tTRUE\t{path}\t{secure}\t{expires}\t{name}\t{value}\n")
            
            print(f"CDP: 成功提取 {len(yt_cookies)} 条 YouTube cookies")
            return netscape_file
            
        except Exception as e:
            print(f"CDP 连接端口 {p} 失败: {e}")
            return None
    
    # 先尝试连接已有的调试端口（扩大扫描范围）
    for p in range(port, port + 5):
        result = try_cdp_connection(p)
        if result:
            return result
    
    # 没有找到已运行的调试端口，尝试启动浏览器
    browsers_to_try = []
    
    # 1. 便携版 Chrome（从 config.json 读取路径）
    project_dir = os.path.dirname(__file__)
    config_path = os.path.join(project_dir, 'config.json')
    if os.path.exists(config_path):
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
            portable_chrome = config.get('portable_chrome_path', '')
            if portable_chrome and os.path.exists(portable_chrome):
                browsers_to_try.append(("便携版Chrome", portable_chrome))
                print(f"发现便携版 Chrome: {portable_chrome}")
        except Exception as e:
            print(f"读取 config.json 失败: {e}")
    
    # 2. 系统 Edge
    edge_paths = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for ep in edge_paths:
        if os.path.exists(ep):
            browsers_to_try.append(("Edge", ep))
            break
    
    # 3. 系统 Chrome
    chrome_paths = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ]
    for cp in chrome_paths:
        if os.path.exists(cp):
            browsers_to_try.append(("Chrome", cp))
            break
    
    for browser_name, browser_path in browsers_to_try:
        print(f"尝试启动带 CDP 调试端口的 {browser_name}: {browser_path}")
        try:
            user_data_dir = os.path.join(project_dir, 'chrome_profile')
            is_portable = (browser_name == "便携版Chrome")
            
            if os.path.exists(config_path):
                try:
                    with open(config_path, 'r', encoding='utf-8') as f:
                        config = json.load(f)
                    custom_udir = config.get('chrome_user_data_dir', '')
                    if custom_udir:
                        user_data_dir = custom_udir
                except:
                    pass
            
            # Edge/Chrome 已在运行时，--remote-debugging-port 会被忽略
            if not is_portable:
                browser_exe = os.path.basename(browser_path)
                check_proc = subprocess.run(
                    ['tasklist', '/FI', f'IMAGENAME eq {browser_exe}'],
                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=5
                )
                if browser_exe.replace('.exe', '').lower() in check_proc.stdout.lower():
                    print(f"{browser_name} 已在运行，无法加 CDP 调试端口，跳过")
                    continue
            else:
                # 便携版 Chrome 如果已在运行但没有 CDP 端口，需要先杀掉再重启
                browser_exe = os.path.basename(browser_path)
                check_proc = subprocess.run(
                    ['tasklist', '/FI', f'IMAGENAME eq {browser_exe}'],
                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=5
                )
                if browser_exe.replace('.exe', '').lower() in check_proc.stdout.lower():
                    print(f"便携版 Chrome 已在运行，尝试先关闭...")
                    try:
                        subprocess.run(['taskkill', '/F', '/IM', browser_exe],
                                      capture_output=True, timeout=5)
                        time.sleep(2)
                    except:
                        pass
            
            launch_cmd = [
                browser_path,
                f'--remote-debugging-port={port}',
                '--remote-allow-origins=*',
                '--no-first-run',
                f'--user-data-dir={user_data_dir}',
            ]
            
            # 便携版 Chrome 使用 headless 模式
            if is_portable:
                launch_cmd.append('--headless=new')
            
            launch_cmd.append('https://www.youtube.com')
            
            print(f"启动命令: {' '.join(launch_cmd[:5])} ... (端口: {port})")
            subprocess.Popen(launch_cmd, creationflags=0x00000008)  # DETACHED_PROCESS
            
            for wait in range(15):
                time.sleep(2)
                result = try_cdp_connection(port)
                if result:
                    return result
                print(f"等待 {browser_name} 启动... ({wait+1}/15)")
            
            print(f"{browser_name} 启动超时，尝试下一个浏览器")
        except Exception as e:
            print(f"启动 {browser_name} CDP 失败: {e}")
    
    print("所有浏览器 CDP 启动均失败")
    return None

def _extract_cookies_from_sqlite():
    """直接从浏览器 SQLite 数据库读取 cookies（旧版浏览器或 v10 加密格式）"""
    import tempfile
    import struct
    
    browser_paths = []
    edge_dirs = [
        os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\User Data\Default\Network\Cookies"),
        os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\User Data\Default\Cookies"),
        os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\User Data\Profile 1\Network\Cookies"),
        os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\User Data\Profile 1\Cookies"),
    ]
    for p in edge_dirs:
        if os.path.exists(p):
            browser_paths.append(("Edge", p))
            break
    chrome_dirs = [
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data\Default\Network\Cookies"),
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data\Default\Cookies"),
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data\Profile 1\Network\Cookies"),
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data\Profile 1\Cookies"),
    ]
    for p in chrome_dirs:
        if os.path.exists(p):
            browser_paths.append(("Chrome", p))
            break
    
    if not browser_paths:
        print("未找到浏览器 cookies 数据库")
        return None
    
    def dpapi_decrypt(encrypted_bytes):
        import ctypes
        import ctypes.wintypes
        class DATA_BLOB(ctypes.Structure):
            _fields_ = [('cbData', ctypes.wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_char))]
        blob_in = DATA_BLOB()
        blob_in.cbData = len(encrypted_bytes)
        blob_in.pbData = ctypes.create_string_buffer(encrypted_bytes, len(encrypted_bytes))
        blob_out = DATA_BLOB()
        if ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
        ):
            decrypted = ctypes.string_at(blob_out.pbData, blob_out.cbData)
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)
            return decrypted
        return None
    
    def decrypt_aes_gcm(key, nonce, ciphertext, tag):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        aesgcm = AESGCM(key)
        try:
            return aesgcm.decrypt(nonce, ciphertext + tag, None)
        except Exception:
            return None
    
    def get_chrome_encryption_key(browser_name):
        if "Edge" in browser_name:
            local_state_path = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\User Data\Local State")
        else:
            local_state_path = os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data\Local State")
        if not os.path.exists(local_state_path):
            return None
        try:
            with open(local_state_path, 'r', encoding='utf-8') as f:
                local_state = json.loads(f.read())
            encrypted_key = base64.b64decode(local_state['os_crypt']['encrypted_key'])
            encrypted_key = encrypted_key[5:]
            return dpapi_decrypt(encrypted_key)
        except Exception as e:
            print(f"获取 {browser_name} 加密密钥失败: {e}")
            return None
    
    for browser_name, cookies_db_path in browser_paths:
        try:
            import shutil, sqlite3
            temp_db = os.path.join(tempfile.gettempdir(), f"cookies_{browser_name}.db")
            copied = False
            for attempt in range(3):
                try:
                    shutil.copy2(cookies_db_path, temp_db)
                    copied = True
                    break
                except PermissionError:
                    import time
                    time.sleep(0.5)
            if not copied:
                print(f"{browser_name} cookies 数据库被锁定（浏览器正在运行）")
                return f"BROWSER:{browser_name.lower()}"
            
            encryption_key = get_chrome_encryption_key(browser_name)
            
            conn = sqlite3.connect(temp_db)
            cursor = conn.cursor()
            cursor.execute(
                "SELECT host_key, name, encrypted_value, path, expires_utc, is_secure, is_httponly "
                "FROM cookies WHERE host_key LIKE '%youtube.com%'"
            )
            rows = cursor.fetchall()
            conn.close()
            try:
                os.remove(temp_db)
            except:
                pass
            
            if not rows:
                print(f"{browser_name} 中无 YouTube cookies")
                continue
            
            netscape_file = os.path.join(tempfile.gettempdir(), "youtube_cookies_auto.txt")
            cookie_count = 0
            v20_count = 0
            
            with open(netscape_file, 'w', encoding='utf-8') as f:
                f.write("# Netscape HTTP Cookie File\n")
                f.write("# Auto-extracted from browser. Do not edit.\n")
                
                for host_key, name, encrypted_value, path, expires_utc, is_secure, is_httponly in rows:
                    value = ""
                    
                    if encrypted_value:
                        if encrypted_value[:3] in (b'v10', b'v11'):
                            if encryption_key:
                                try:
                                    nonce = encrypted_value[3:15]
                                    ciphertext_tag = encrypted_value[15:]
                                    ciphertext = ciphertext_tag[:-16]
                                    tag = ciphertext_tag[-16:]
                                    decrypted = decrypt_aes_gcm(encryption_key, nonce, ciphertext, tag)
                                    if decrypted:
                                        value = decrypted.decode('utf-8', errors='replace')
                                except Exception as e:
                                    print(f"AES-GCM 解密失败 ({name}): {e}")
                        elif encrypted_value[:3] == b'v20':
                            v20_count += 1
                            continue
                        else:
                            try:
                                decrypted = dpapi_decrypt(encrypted_value)
                                if decrypted:
                                    value = decrypted.decode('utf-8', errors='replace')
                            except Exception as e:
                                print(f"DPAPI 解密失败 ({name}): {e}")
                    
                    if not value:
                        continue
                    
                    if expires_utc and expires_utc > 0:
                        expires_unix = int((expires_utc - 11644473600000000) / 1000000)
                    else:
                        expires_unix = 0
                    
                    domain_specified = "TRUE" if host_key.startswith(".") else "FALSE"
                    secure = "TRUE" if is_secure else "FALSE"
                    f.write(f"{host_key}\t{domain_specified}\t{path}\t{secure}\t{expires_unix}\t{name}\t{value}\n")
                    cookie_count += 1
            
            if v20_count > 0 and cookie_count == 0:
                print(f"{browser_name} 使用 v20 加密（Application-Bound），SQLite 方式无法解密 {v20_count} 条 cookies")
                try:
                    os.remove(netscape_file)
                except:
                    pass
                continue
            
            if cookie_count > 0:
                print(f"从 {browser_name} SQLite 提取了 {cookie_count} 条 YouTube cookies (v20跳过{v20_count}条)")
                return netscape_file
            else:
                print(f"{browser_name} 中 YouTube cookies 均无法解密")
                try:
                    os.remove(netscape_file)
                except:
                    pass
                
        except Exception as e:
            print(f"从 {browser_name} 提取 cookies 失败: {e}")
    
    return None

def detect_stream_type(file_path, ffmpeg_dir):
    """使用 ffmpeg 检测文件的流类型，返回 'video', 'audio', 或 'unknown'"""
    ffmpeg_path = os.path.join(ffmpeg_dir, "ffmpeg.exe") if ffmpeg_dir else "ffmpeg"
    if not os.path.exists(ffmpeg_path):
        ffmpeg_path = "ffmpeg"
    try:
        # ffmpeg -i 不加输出文件会报错但会在 stderr 输出流信息
        result = subprocess.run(
            [ffmpeg_path, "-i", file_path],
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=10
        )
        output = result.stderr
        # 解析 "Stream #0:0: Video: xxx" 或 "Stream #0:0: Audio: xxx"
        # 注意：旧版 ffmpeg 遇到 AV1/VP9 等不支持的编码会显示 "Video: none"，
        # 此时需要通过文件名中的 .f数字 来判断（.f399=视频 .f251=音频）
        has_video = False
        has_audio = False
        for line in output.split('\n'):
            if 'Stream' in line and 'Video:' in line:
                # 排除 "Video: none"（ffmpeg 不认识的编码，实际上仍是视频）
                # 通过文件名里的 .f数字 来辅助判断
                codec_match = re.search(r'Video:\s*(\w+)', line)
                if codec_match and codec_match.group(1).lower() != 'none':
                    has_video = True
            if 'Stream' in line and 'Audio:' in line:
                has_audio = True
        if has_video:
            return "video"
        elif has_audio:
            return "audio"
    except Exception as e:
        print(f"ffmpeg 检测流类型失败: {e}")
    return "unknown"

def merge_ytdlp_temp_files(output_dir, existing_files_before):
    """检测并合并 yt-dlp 下载后遗留的临时分片文件（.f251, .f399, .temp 等）"""
    
    ffmpeg_dir = os.path.join(os.path.dirname(__file__), "ffmpeg", "bin")
    ffmpeg_dir = os.path.normpath(ffmpeg_dir)
    ffmpeg_path = os.path.join(ffmpeg_dir, "ffmpeg.exe")
    if not os.path.exists(ffmpeg_path):
        ffmpeg_path = "ffmpeg"
        ffmpeg_dir = ""
    
    # 查找所有新产生的分片文件（.f数字.扩展名 和 .temp）
    current_files = set(os.listdir(output_dir))
    new_files = current_files - existing_files_before
    
    # 按 base_name 分组（去掉 .f数字 部分）
    import re
    groups = {}
    for f in new_files:
        # 匹配 .f数字.扩展名 格式（如 .f251.webm, .f399.mp4）
        match = re.match(r'(.+)\.f\d+\.(.+)$', f)
        if match:
            base = match.group(1)
            ext = match.group(2)
            if base not in groups:
                groups[base] = []
            groups[base].append((f, ext))
        # 也处理 .temp 文件
        elif f.endswith('.temp'):
            base = f[:-5]  # 去掉 .temp
            for other_f in new_files:
                other_match = re.match(r'(.+)\.f\d+\..+$', other_f)
                if other_match and other_match.group(1) == base:
                    if base not in groups:
                        groups[base] = []
                    groups[base].append((f, 'temp'))
                    break
    
    if not groups:
        return None
    
    print(f"检测到 {len(groups)} 组未合并的 yt-dlp 分片文件")
    
    merged_paths = []
    for base, parts in groups.items():
        # 过滤掉 .temp 文件，只保留实际媒体文件
        media_parts = [(f, ext) for f, ext in parts if ext != 'temp']
        temp_parts = [(f, ext) for f, ext in parts if ext == 'temp']
        
        if len(media_parts) < 1:
            print(f"跳过 {base}: 只有 .temp 文件，无法合并")
            for f, _ in temp_parts:
                try:
                    os.remove(os.path.join(output_dir, f))
                except:
                    pass
            continue
        
        print(f"合并分片: {[f for f, _ in media_parts]}")
        
        # 使用 ffprobe 检测每个文件的流类型
        video_file = None
        audio_file = None
        
        for f, ext in media_parts:
            fpath = os.path.join(output_dir, f)
            stream_type = detect_stream_type(fpath, ffmpeg_dir)
            print(f"  {f} -> 流类型: {stream_type}")
            if stream_type == "video" and video_file is None:
                video_file = fpath
            elif stream_type == "audio" and audio_file is None:
                audio_file = fpath
        
        # ffprobe 检测失败的回退策略：按 yt-dlp format id 规则
        # .f数字 中，数字 >= 300 的一般是视频（如 330, 399），数字 < 300 的一般是音频（如 251, 250）
        # 或按文件大小：大的通常是视频，小的是音频
        if video_file is None and audio_file is None and len(media_parts) >= 2:
            def get_format_id(x):
                m = re.search(r'\.f(\d+)\.', x[0])
                return int(m.group(1)) if m else 0
            sorted_by_fmt = sorted(media_parts, key=get_format_id, reverse=True)
            video_file = os.path.join(output_dir, sorted_by_fmt[0][0])
            audio_file = os.path.join(output_dir, sorted_by_fmt[1][0])
            print(f"ffprobe 未检测到流类型，按 .f数字 回退: 视频={sorted_by_fmt[0][0]}, 音频={sorted_by_fmt[1][0]}")
        elif video_file is None and len(media_parts) == 1:
            video_file = os.path.join(output_dir, media_parts[0][0])
        
        # 安全的输出文件名
        safe_base = re.sub(r'[^\w\-.]', '_', base)
        output_ext = '.mp4'
        output_path = os.path.join(output_dir, f"{safe_base}{output_ext}")
        counter = 1
        while os.path.exists(output_path):
            output_path = os.path.join(output_dir, f"{safe_base}_{counter}{output_ext}")
            counter += 1
        
        try:
            if audio_file and video_file and video_file != audio_file:
                # 合并视频+音频
                ffmpeg_cmd = [ffmpeg_path, "-i", video_file, "-i", audio_file, "-c:v", "libx264", "-c:a", "aac", "-movflags", "+faststart", output_path]
            elif video_file:
                # 只有视频流，转码为 mp4
                ffmpeg_cmd = [ffmpeg_path, "-i", video_file, "-c:v", "libx264", "-c:a", "aac", "-movflags", "+faststart", output_path]
            elif audio_file:
                # 只有音频流，转码为 mp4（音频）
                ffmpeg_cmd = [ffmpeg_path, "-i", audio_file, "-c:a", "aac", output_path]
            else:
                continue
            
            print(f"执行 ffmpeg 合并: {' '.join(ffmpeg_cmd)}")
            result = subprocess.run(ffmpeg_cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)
            
            if result.returncode == 0 and os.path.exists(output_path):
                print(f"ffmpeg 合并成功: {output_path}")
                merged_paths.append(output_path)
                for f, _ in parts:
                    try:
                        os.remove(os.path.join(output_dir, f))
                        print(f"已清理分片文件: {f}")
                    except:
                        pass
            else:
                print(f"ffmpeg 合并失败: {result.stderr[:300]}")
                # 尝试 copy 模式
                try:
                    if audio_file and video_file and video_file != audio_file:
                        ffmpeg_cmd2 = [ffmpeg_path, "-i", video_file, "-i", audio_file, "-c", "copy", output_path]
                    elif video_file:
                        ffmpeg_cmd2 = [ffmpeg_path, "-i", video_file, "-c", "copy", output_path]
                    elif audio_file:
                        ffmpeg_cmd2 = [ffmpeg_path, "-i", audio_file, "-c", "copy", output_path]
                    else:
                        continue
                    print(f"尝试 copy 模式合并: {' '.join(ffmpeg_cmd2)}")
                    result2 = subprocess.run(ffmpeg_cmd2, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)
                    if result2.returncode == 0 and os.path.exists(output_path):
                        print(f"copy 模式合并成功: {output_path}")
                        merged_paths.append(output_path)
                        for f, _ in parts:
                            try:
                                os.remove(os.path.join(output_dir, f))
                            except:
                                pass
                    else:
                        print(f"copy 模式也失败: {result2.stderr[:200]}")
                except Exception as e2:
                    print(f"copy 模式出错: {e2}")
        except Exception as e:
            print(f"合并出错: {e}")
    
    if merged_paths:
        merged_paths.sort(key=lambda x: os.path.getmtime(x), reverse=True)
        return merged_paths[0]
    return None

def convert_to_mp4(video_path, output_dir):
    """使用 ffmpeg 将视频转换为 mp4 格式（如果还不是 mp4）"""
    if video_path and not video_path.lower().endswith('.mp4'):
        try:
            ffmpeg_path = os.path.join(os.path.dirname(__file__), "ffmpeg", "bin", "ffmpeg.exe")
            ffmpeg_path = os.path.normpath(ffmpeg_path)
            if not os.path.exists(ffmpeg_path):
                ffmpeg_path = "ffmpeg"
            
            base_name = os.path.splitext(os.path.basename(video_path))[0]
            mp4_path = os.path.join(output_dir, f"{base_name}.mp4")
            
            # 避免文件名冲突
            counter = 1
            while os.path.exists(mp4_path):
                mp4_path = os.path.join(output_dir, f"{base_name}_{counter}.mp4")
                counter += 1
            
            print(f"正在使用 ffmpeg 转换为 mp4: {video_path} -> {mp4_path}")
            ffmpeg_cmd = [ffmpeg_path, "-i", video_path, "-c:v", "libx264", "-c:a", "aac", "-movflags", "+faststart", mp4_path]
            result = subprocess.run(ffmpeg_cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)
            
            if result.returncode == 0 and os.path.exists(mp4_path):
                print(f"ffmpeg 转换成功: {mp4_path}")
                try:
                    os.remove(video_path)
                    print(f"已删除原始文件: {video_path}")
                except Exception as e:
                    print(f"删除原始文件失败: {e}")
                return mp4_path
            else:
                print(f"ffmpeg 转换失败: {result.stderr}")
                return video_path
        except Exception as e:
            print(f"ffmpeg 转换出错: {e}")
            return video_path
    return video_path

def download_with_yt_dlp(url, output_dir):
    """使用 yt-dlp 下载视频（适用于 YouTube 及 you-get 失败时的回退）"""
    try:
        # 查找内置 ffmpeg 路径
        ffmpeg_dir = os.path.join(os.path.dirname(__file__), "ffmpeg", "bin")
        ffmpeg_dir = os.path.normpath(ffmpeg_dir)
        
        # 构建yt-dlp命令
        yt_dlp_cmd = [sys.executable, "-m", "yt_dlp", "--no-playlist", "--merge-output-format", "mp4", "--remux-video", "mp4", "-o", os.path.join(output_dir, "%(title)s.%(ext)s")]
        
        # 添加 ffmpeg 路径
        if os.path.exists(ffmpeg_dir):
            yt_dlp_cmd.extend(["--ffmpeg-location", ffmpeg_dir])
        
        # YouTube 链接自动添加代理（国内直连会被 SSL 拦截）
        proxy = None
        if is_youtube_url(url):
            proxy = get_system_proxy()
            if proxy:
                yt_dlp_cmd.extend(["--proxy", proxy])
                print(f"YouTube 使用代理: {proxy}")
            else:
                print("未检测到系统代理，YouTube 下载可能失败（需要翻墙）")
        
        yt_dlp_cmd.append(url)
        
        # 处理 cookies
        cookies_to_use = None
        use_cookies_from_browser = None  # 浏览器名，用于 --cookies-from-browser
        if is_youtube_url(url):
            # 优先级1：自动从浏览器提取（永远是最新的）
            auto_cookies = auto_extract_youtube_cookies()
            if auto_cookies:
                if auto_cookies.startswith("BROWSER:"):
                    # 浏览器正在运行，文件被锁，让 yt-dlp 直接从浏览器读取
                    use_cookies_from_browser = auto_cookies[8:]  # 提取浏览器名
                    print(f"将使用 --cookies-from-browser {use_cookies_from_browser}")
                else:
                    print(f"自动从浏览器提取了 YouTube cookies")
                    cookies_to_use = auto_cookies
            else:
                # 优先级2：手动维护的 cookies 文件
                yt_cookies_raw = get_youtube_cookies_path()
                if yt_cookies_raw:
                    print(f"使用手动 cookies 文件: {yt_cookies_raw}")
                    try:
                        with open(yt_cookies_raw, 'r', encoding='utf-8', errors='replace') as f:
                            content = f.read()
                        if content.strip().startswith('[') and content.strip().endswith(']'):
                            import tempfile
                            cookies = json.loads(content)
                            netscape_cookies_file = os.path.join(tempfile.gettempdir(), "youtube_cookies_netscape.txt")
                            with open(netscape_cookies_file, 'w', encoding='utf-8', errors='replace') as f:
                                f.write("# Netscape HTTP Cookie File\n")
                                f.write("# This is a generated file!  Do not edit.\n")
                                for cookie in cookies:
                                    domain = cookie.get("domain", ".youtube.com")
                                    domain_specified = "TRUE" if domain.startswith(".") else "FALSE"
                                    path = cookie.get("path", "/")
                                    secure = "TRUE" if cookie.get("secure", False) else "FALSE"
                                    expires = str(int(cookie.get("expirationDate", 0))) if cookie.get("expirationDate") else "0"
                                    name = cookie.get("name", "")
                                    value = cookie.get("value", "")
                                    if name and value:
                                        f.write(f"{domain}\t{domain_specified}\t{path}\t{secure}\t{expires}\t{name}\t{value}\n")
                            cookies_to_use = netscape_cookies_file
                            print("YouTube cookies JSON格式已转换为Netscape格式")
                        else:
                            cookies_to_use = yt_cookies_raw
                    except Exception as e:
                        print(f"处理YouTube cookies文件失败: {e}")
                        cookies_to_use = yt_cookies_raw
                else:
                    print("未找到有效的YouTube cookies文件，尝试无cookies下载")
        elif 'bilibili' in url:
            cookies_file = os.path.join(os.path.dirname(__file__), "cookies.txt")
            if os.path.exists(cookies_file):
                try:
                    with open(cookies_file, 'r', encoding='utf-8', errors='replace') as f:
                        content = f.read()
                    if content.strip().startswith('[') and content.strip().endswith(']'):
                        import json
                        import tempfile
                        cookies = json.loads(content)
                        netscape_cookies_file = os.path.join(tempfile.gettempdir(), "bilibili_cookies_netscape.txt")
                        with open(netscape_cookies_file, 'w', encoding='utf-8', errors='replace') as f:
                            f.write("# Netscape HTTP Cookie File\n")
                            f.write("# This is a generated file!  Do not edit.\n")
                            for cookie in cookies:
                                domain = cookie.get("domain", ".bilibili.com")
                                domain_specified = "TRUE" if domain.startswith(".") else "FALSE"
                                path = cookie.get("path", "/")
                                secure = "TRUE" if cookie.get("secure", False) else "FALSE"
                                expires = str(int(cookie.get("expirationDate", 0))) if cookie.get("expirationDate") else "0"
                                name = cookie.get("name", "")
                                value = cookie.get("value", "")
                                if name and value:
                                    f.write(f"{domain}\t{domain_specified}\t{path}\t{secure}\t{expires}\t{name}\t{value}\n")
                        cookies_to_use = netscape_cookies_file
                    else:
                        cookies_to_use = cookies_file
                except Exception as e:
                    print(f"处理cookies文件失败: {e}")
        else:
            print("非bilibili/YouTube视频，不使用cookies文件")
        
        # 先尝试带 cookies 文件下载
        result = None
        if cookies_to_use:
            cmd_with_cookies = yt_dlp_cmd[:-1] + ["--cookies", cookies_to_use, url]
            print(f"执行yt-dlp命令（带cookies文件）: {' '.join(cmd_with_cookies)}")
            existing_files_before = set(os.listdir(output_dir)) if os.path.exists(output_dir) else set()
            result = subprocess.run(cmd_with_cookies, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)
            
            # 检查是否有视频文件被下载（排除 .temp 后缀和太小的文件）
            files = os.listdir(output_dir)
            video_files = [f for f in files if f.endswith(('.mp4', '.flv', '.avi', '.mkv', '.webm')) 
                          and f not in existing_files_before
                          and '.temp' not in f
                          and os.path.getsize(os.path.join(output_dir, f)) > 10240]
            
            if video_files:
                video_files.sort(key=lambda x: os.path.getmtime(os.path.join(output_dir, x)), reverse=True)
                video_path = os.path.join(output_dir, video_files[0])
                return convert_to_mp4(video_path, output_dir)
            
            # 没有完整视频文件，检查是否有未合并的分片文件
            merged = merge_ytdlp_temp_files(output_dir, existing_files_before)
            if merged:
                return merged
            
            # cookies 文件失败
            print(f"带cookies文件下载失败: {result.stderr[:200]}")
        
        # 尝试 --cookies-from-browser（浏览器运行时自动提取）
        if use_cookies_from_browser:
            cmd_browser = yt_dlp_cmd[:-1] + [f"--cookies-from-browser", use_cookies_from_browser, url]
            print(f"执行yt-dlp命令（cookies-from-browser {use_cookies_from_browser}）: {' '.join(cmd_browser)}")
            existing_files_before = set(os.listdir(output_dir)) if os.path.exists(output_dir) else set()
            try:
                result = subprocess.run(cmd_browser, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)
                
                files = os.listdir(output_dir)
                video_files = [f for f in files if f.endswith(('.mp4', '.flv', '.avi', '.mkv', '.webm')) 
                              and f not in existing_files_before
                              and '.temp' not in f
                              and os.path.getsize(os.path.join(output_dir, f)) > 10240]
                
                if video_files:
                    video_files.sort(key=lambda x: os.path.getmtime(os.path.join(output_dir, x)), reverse=True)
                    video_path = os.path.join(output_dir, video_files[0])
                    return convert_to_mp4(video_path, output_dir)
                
                merged = merge_ytdlp_temp_files(output_dir, existing_files_before)
                if merged:
                    return merged
                
                print(f"cookies-from-browser 下载失败: {result.stderr[:200]}")
            except Exception as browser_err:
                print(f"cookies-from-browser 执行出错: {browser_err}")
        
        # 最后：无 cookies 下载
        print(f"执行yt-dlp命令（无cookies）: {' '.join(yt_dlp_cmd)}")
        existing_files_before = set(os.listdir(output_dir)) if os.path.exists(output_dir) else set()
        result = subprocess.run(yt_dlp_cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)
        
        files = os.listdir(output_dir)
        video_files = [f for f in files if f.endswith(('.mp4', '.flv', '.avi', '.mkv', '.webm')) 
                      and f not in existing_files_before
                      and '.temp' not in f
                      and os.path.getsize(os.path.join(output_dir, f)) > 10240]
        
        if video_files:
            video_files.sort(key=lambda x: os.path.getmtime(os.path.join(output_dir, x)), reverse=True)
            video_path = os.path.join(output_dir, video_files[0])
            return convert_to_mp4(video_path, output_dir)
        
        # 没有完整视频文件，检查是否有未合并的分片文件
        merged = merge_ytdlp_temp_files(output_dir, existing_files_before)
        if merged:
            return merged
        
        print(f"yt-dlp下载失败，未找到视频文件。错误信息: {result.stderr if result else 'N/A'}")
        return None
    except Exception as e:
        print(f"yt-dlp下载错误: {e}")
        return None

# 注册消息处理器
from nonebot.adapters.onebot.v11 import PrivateMessageEvent

# 使用正确的方式注册消息处理器，只处理私聊消息
from nonebot.rule import Rule
from nonebot.adapters.onebot.v11 import PrivateMessageEvent

def is_private_message():
    async def _(event):
        return isinstance(event, PrivateMessageEvent)
    return Rule(_)

handle_message = on_message(rule=is_private_message())

@handle_message.handle()
async def _(bot, event: PrivateMessageEvent):
    print(f"收到私聊消息: {event.message}")
    msg = str(event.message)
    
    # ===== cookies 更新命令 =====
    if msg.strip().startswith('/cookies'):
        cookies_content = msg.strip()[len('/cookies'):].strip()
        if not cookies_content:
            await bot.send(event, Message(
                "使用方法:\n"
                "/cookies [JSON格式的cookies内容]\n\n"
                "获取方法:\n"
                "1. Chrome/Edge 安装 Get cookies.txt LOCALLY 扩展\n"
                "2. 打开 youtube.com 并登录\n"
                "3. 点击扩展导出 cookies\n"
                "4. 复制 JSON 内容发送给机器人\n\n"
                "当前 cookies 状态: " + ("✅ 文件存在" if os.path.exists(os.path.join(os.path.dirname(__file__), "youtube_cookies.txt")) else "❌ 文件不存在")
            ))
            return
        
        try:
            # 验证是否为有效 JSON
            parsed = json.loads(cookies_content)
            if not isinstance(parsed, list):
                await bot.send(event, Message("❌ cookies 格式错误：需要 JSON 数组格式"))
                return
            
            # 保存到文件
            cookies_path = os.path.join(os.path.dirname(__file__), "youtube_cookies.txt")
            with open(cookies_path, 'w', encoding='utf-8') as f:
                json.dump(parsed, f, ensure_ascii=False, indent=4)
            
            cookie_count = len(parsed)
            domains = set(c.get('domain', '') for c in parsed)
            await bot.send(event, Message(
                f"✅ YouTube cookies 更新成功！\n"
                f"Cookies 数量: {cookie_count}\n"
                f"域名: {', '.join(d for d in domains if d)}"
            ))
            print(f"YouTube cookies 已更新，共 {cookie_count} 条")
        except json.JSONDecodeError as e:
            await bot.send(event, Message(f"❌ JSON 解析失败: {e}\n请确保发送的是完整的 JSON 格式"))
        except Exception as e:
            await bot.send(event, Message(f"❌ 更新失败: {e}"))
        return
    
    # ===== cookies 状态查询 =====
    if msg.strip() == '/cookies状态' or msg.strip() == '/cookie':
        cookies_path = os.path.join(os.path.dirname(__file__), "youtube_cookies.txt")
        proxy = get_system_proxy()
        status_parts = ["📊 Bot 状态:"]
        
        if os.path.exists(cookies_path):
            try:
                with open(cookies_path, 'r', encoding='utf-8') as f:
                    content = f.read()
                cookies = json.loads(content)
                expired = 0
                import time
                now = time.time()
                for c in cookies:
                    exp = c.get('expirationDate', 0)
                    if exp and exp < now:
                        expired += 1
                status_parts.append(f"🍪 YouTube cookies: {len(cookies)} 条 ({expired} 条已过期)")
            except:
                status_parts.append("🍪 YouTube cookies: 文件存在但格式错误")
        else:
            status_parts.append("🍪 YouTube cookies: ❌ 不存在")
        
        status_parts.append(f"🌐 代理: {proxy or '未检测到'}")
        status_parts.append(f"🎬 ffmpeg: {'✅ 已安装' if os.path.exists(os.path.join(os.path.dirname(__file__), 'ffmpeg', 'bin', 'ffmpeg.exe')) else '❌ 未安装'}")
        
        # 便携版 Chrome 状态
        config_path = os.path.join(os.path.dirname(__file__), 'config.json')
        portable_chrome = ""
        if os.path.exists(config_path):
            try:
                with open(config_path, 'r', encoding='utf-8') as f:
                    config = json.load(f)
                portable_chrome = config.get('portable_chrome_path', '')
            except:
                pass
        if portable_chrome:
            chrome_exists = os.path.exists(portable_chrome)
            status_parts.append(f"🌐 便携版Chrome: {'✅ ' + os.path.basename(portable_chrome) if chrome_exists else '❌ 路径无效'}")
        else:
            status_parts.append("🌐 便携版Chrome: 未配置（在 config.json 中设置 portable_chrome_path）")
        
        await bot.send(event, Message('\n'.join(status_parts)))
        return
    
    # ===== 帮助命令 =====
    if msg.strip() in ['/help', '/帮助']:
        await bot.send(event, Message(
            "🤖 视频下载机器人命令:\n\n"
            "📎 发送视频链接 → 自动下载\n"
            "  支持: B站/小红书/YouTube/X\n\n"
            "/cookies [JSON] → 更新YouTube cookies\n"
            "/cookies → 查看 cookies 使用说明\n"
            "/cookie → 查看当前状态\n"
            "/help → 显示此帮助"
        ))
        return
    
    # ===== 检测视频链接 =====
    if any(platform in msg for platform in PLATFORM_KEYWORDS):
        print(f"检测到视频链接: {msg}")
        await bot.send(event, Message("正在下载视频，请稍候..."))
        
        # 创建下载目录
        download_dir = os.path.join(os.path.dirname(__file__), "download")
        if not os.path.exists(download_dir):
            os.makedirs(download_dir)
        print(f"使用下载目录: {download_dir}")
        
        # 提取链接
        import re
        import html
        url_pattern = r'https?://[^\s]+'
        urls = re.findall(url_pattern, msg)
        # 解码 HTML 实体（QQ 消息中 & 会被转义为 &amp;）
        urls = [html.unescape(u) for u in urls]
        print(f"提取到链接: {urls}")
        
        if urls:
            # 解析短链接（如 b23.tv）
            video_url = await asyncio.to_thread(resolve_short_url, urls[0])
            print(f"最终下载链接: {video_url}")
            # 下载/合并为阻塞操作，放到线程中避免阻塞NoneBot事件循环
            video_path = await asyncio.to_thread(download_video, video_url, download_dir)
            print(f"视频下载结果: {video_path}")
            if video_path:
                # 上传视频
                try:
                    await bot.send(event, Message(f"视频下载完成，正在上传..."))
                    abs_video_path = os.path.abspath(video_path)
                    file_name = os.path.basename(abs_video_path)
                    file_ext = os.path.splitext(file_name)[1]
                    file_size_mb = os.path.getsize(abs_video_path) / (1024 * 1024)
                    print(f"视频文件: {file_name}, 大小: {file_size_mb:.1f}MB")

                    # 如果文件名已包含视频后缀，去掉后缀避免 NapCat 追加 .mp4 导致双后缀
                    video_exts = ('.mp4', '.flv', '.avi', '.mkv', '.webm')
                    name_without_ext = file_name
                    if file_name.lower().endswith(video_exts):
                        name_without_ext = os.path.splitext(file_name)[0]

                    # NapCat 对中文路径文件上传可能失败，先复制为纯 ASCII 临时文件
                    import shutil
                    upload_path = abs_video_path
                    temp_file = None
                    try:
                        file_name.encode('ascii')
                    except UnicodeEncodeError:
                        temp_file = os.path.join(os.path.dirname(abs_video_path), f"video_upload{file_ext}")
                        counter = 1
                        while os.path.exists(temp_file):
                            temp_file = os.path.join(os.path.dirname(abs_video_path), f"video_upload_{counter}{file_ext}")
                            counter += 1
                        shutil.copy2(abs_video_path, temp_file)
                        upload_path = temp_file
                        print(f"文件名含非ASCII字符，已复制为临时文件: {os.path.basename(temp_file)}")

                    try:
                        upload_ok = False

                        # 方式1：使用视频消息发送（CQ:video，YouTube 必须用它）
                        print(f"尝试视频消息发送: user_id={event.user_id}, file={upload_path}")
                        try:
                            video_msg = Message(f"[CQ:video,file=file:///{upload_path.replace(os.sep, '/')}]")
                            await bot.send(event, video_msg)
                            upload_ok = True
                            print("视频消息发送成功")
                        except Exception as video_err:
                            print(f"视频消息发送失败: {video_err}")

                        # 方式2：使用 upload_private_file 上传文件（备用）
                        if not upload_ok:
                            print(f"尝试私聊文件上传: user_id={event.user_id}, file={upload_path}")
                            try:
                                await bot.call_api(
                                    "upload_private_file",
                                    user_id=event.user_id,
                                    file=upload_path,
                                    name=name_without_ext,
                                )
                                upload_ok = True
                                print("私聊文件上传成功")
                            except Exception as file_err:
                                print(f"私聊文件上传失败: {file_err}")

                        if upload_ok:
                            await bot.send(event, Message(f"视频上传成功！"))
                        else:
                            await bot.send(event, Message("视频上传失败，所有方式均不可用"))
                    finally:
                        if temp_file and os.path.exists(temp_file):
                            try:
                                os.remove(temp_file)
                            except:
                                pass
                except Exception as e:
                    print(f"上传失败: {e}")
                    await bot.send(event, Message(f"上传失败: {e}"))
            else:
                await bot.send(event, Message("视频下载失败，请检查链接是否正确"))
        else:
            await bot.send(event, Message("未检测到有效链接"))
    else:
        print(f"未检测到视频链接: {msg}")

# GUI类
class BotDownloadGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("Bot-Download 配置")
        self.root.geometry("500x400")
        
        # 配置文件路径
        self.config_file = os.path.join(os.path.dirname(__file__), "config.json")
        
        # 创建主框架
        self.main_frame = ttk.Frame(root, padding="10")
        self.main_frame.pack(fill=tk.BOTH, expand=True)
        
        # QQ账号配置
        ttk.Label(self.main_frame, text="QQ机器人配置", font=("Arial", 12, "bold")).pack(pady=10)
        
        # 创建配置框架
        config_frame = ttk.Frame(self.main_frame)
        config_frame.pack(fill=tk.X, pady=5)
        
        # NapCat路径
        ttk.Label(config_frame, text="NapCat路径:", width=10).grid(row=0, column=0, sticky=tk.W, pady=5)
        self.napcat_path_var = tk.StringVar()
        ttk.Entry(config_frame, textvariable=self.napcat_path_var, width=30).grid(row=0, column=1, sticky=tk.W, pady=5)
        ttk.Button(config_frame, text="浏览", command=self.browse_napcat).grid(row=0, column=2, padx=5, pady=5)
        
        # 群号白名单
        ttk.Label(config_frame, text="允许的群号:", width=10).grid(row=1, column=0, sticky=tk.W, pady=5)
        self.allowed_groups_var = tk.StringVar()
        ttk.Entry(config_frame, textvariable=self.allowed_groups_var, width=30).grid(row=1, column=1, sticky=tk.W, pady=5)
        ttk.Label(config_frame, text="逗号分隔", width=10).grid(row=1, column=2, sticky=tk.W, pady=5)
        
        # 启动按钮
        self.start_btn = ttk.Button(self.main_frame, text="启动机器人", command=self.start_bot)
        self.start_btn.pack(pady=10)
        
        # 停止按钮
        self.stop_btn = ttk.Button(self.main_frame, text="停止机器人", command=self.stop_bot, state=tk.DISABLED)
        self.stop_btn.pack(pady=5)
        
        # 状态标签
        self.status_var = tk.StringVar()
        self.status_var.set("未启动")
        ttk.Label(self.main_frame, textvariable=self.status_var).pack(pady=5)
        
        # 日志文本
        ttk.Label(self.main_frame, text="运行日志:", font=("Arial", 10, "bold")).pack(anchor=tk.W, pady=5)
        self.log_text = tk.Text(self.main_frame, height=10, state=tk.DISABLED)
        self.log_text.pack(fill=tk.BOTH, expand=True)
        
        # 机器人进程
        self.bot_process = None
        self.gocq_process = None
        
        # 加载配置
        self.load_config()
    
    def load_config(self):
        """加载配置"""
        if os.path.exists(self.config_file):
            try:
                import json
                with open(self.config_file, 'r', encoding='utf-8', errors='replace') as f:
                    config = json.load(f)
                    if 'napcat_path' in config:
                        self.napcat_path_var.set(config['napcat_path'])
                    if 'allowed_groups' in config:
                        self.allowed_groups_var.set(','.join(config['allowed_groups']))
            except Exception as e:
                print(f"加载配置失败: {e}")
    
    def save_config(self):
        """保存配置（保留已有字段，只更新 GUI 管理的字段）"""
        try:
            import json
            allowed_groups = []
            if hasattr(self, 'allowed_groups_var'):
                allowed_groups = [
                    group_id.strip()
                    for group_id in self.allowed_groups_var.get().split(',')
                    if group_id.strip()
                ]
            # 先读取现有配置，保留非 GUI 管理的字段
            config = {}
            if os.path.exists(self.config_file):
                try:
                    with open(self.config_file, 'r', encoding='utf-8', errors='replace') as f:
                        config = json.load(f)
                except:
                    pass
            # 只更新 GUI 管理的字段
            config['napcat_path'] = self.napcat_path_var.get()
            config['allowed_groups'] = allowed_groups
            with open(self.config_file, 'w', encoding='utf-8', errors='replace') as f:
                json.dump(config, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"保存配置失败: {e}")
    
    def browse_napcat(self):
        file_path = filedialog.askopenfilename(title="选择NapCat可执行文件", filetypes=[("可执行文件", "*.bat"), ("可执行文件", "*.exe"), ("所有文件", "*.*")])
        if file_path:
            self.napcat_path_var.set(file_path)
    
    def start_bot(self):
        napcat_path = self.napcat_path_var.get()
        
        if not napcat_path or not os.path.exists(napcat_path):
            messagebox.showerror("错误", "请选择有效的NapCat可执行文件")
            return
        
        # 保存配置
        self.save_config()
        
        # 启动NapCat
        self.log("正在启动NapCat...")
        try:
            self.gocq_process = subprocess.Popen([napcat_path], cwd=os.path.dirname(napcat_path))
            self.log("NapCat启动成功")
        except Exception as e:
            self.log(f"NapCat启动失败: {e}")
            messagebox.showerror("错误", f"NapCat启动失败: {e}")
            return
        
        # 启动机器人线程
        threading.Thread(target=self.run_bot, daemon=True).start()
        self.status_var.set("机器人已启动")
        self.start_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)
        self.log("机器人正在启动...")
    
    def stop_bot(self):
        if self.gocq_process:
            self.gocq_process.terminate()
            self.log("NapCat已停止")
        
        # 这里需要停止NoneBot进程
        # 由于NoneBot是在线程中运行的，需要通过其他方式停止
        self.status_var.set("机器人已停止")
        self.start_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED)
        self.log("机器人已停止")
    
    def clean_download_dir(self):
        """清理下载目录，删除10分钟前的文件"""
        import time
        download_dir = os.path.join(os.path.dirname(__file__), "download")
        while True:
            try:
                if os.path.exists(download_dir):
                    current_time = time.time()
                    for root, dirs, files in os.walk(download_dir):
                        for file in files:
                            file_path = os.path.join(root, file)
                            # 检查文件修改时间是否超过10分钟
                            if current_time - os.path.getmtime(file_path) > 600:  # 600秒 = 10分钟
                                os.remove(file_path)
                                print(f"清理过期文件: {file_path}")
                        # 清理空目录
                        for dir in dirs:
                            dir_path = os.path.join(root, dir)
                            if not os.listdir(dir_path):
                                os.rmdir(dir_path)
                                print(f"清理空目录: {dir_path}")
                # 每10分钟清理一次
                time.sleep(600)
            except Exception as e:
                print(f"清理下载目录失败: {e}")
                # 发生错误后，等待1分钟再尝试
                time.sleep(60)

    def run_bot(self):
        # 启动定时清理线程
        import threading
        cleanup_thread = threading.Thread(target=self.clean_download_dir, daemon=True)
        cleanup_thread.start()
        
        # 配置NoneBot
        nonebot.init()
        driver = nonebot.get_driver()
        # 正确的适配器注册方式
        from nonebot.adapters.onebot.v11 import Adapter
        driver.register_adapter(Adapter)
        
        # 加载插件
        nonebot.load_plugins("./plugins")
        
        # 运行机器人
        try:
            nonebot.run()
        except Exception as e:
            self.log(f"机器人运行错误: {e}")
    
    def log(self, message):
        self.log_text.config(state=tk.NORMAL)
        self.log_text.insert(tk.END, f"{message}\n")
        self.log_text.config(state=tk.DISABLED)
        self.log_text.see(tk.END)

# 主函数
def main():
    root = tk.Tk()
    app = BotDownloadGUI(root)
    root.mainloop()

if __name__ == "__main__":
    main()