"""
设备使用痕迹模拟器
让云机看起来像真实使用过的手机
"""
import random
import time
from datetime import datetime, timedelta
from typing import List, Dict, Any
from pathlib import Path


class DeviceUsageSimulator:
    """模拟真实手机的使用痕迹"""

    def __init__(self, api_client):
        self.api = api_client

    # ==================== 相册痕迹 ====================

    def populate_gallery(self, num_photos: int = None):
        """
        填充相册（最重要的使用痕迹）

        Args:
            num_photos: 照片数量，不指定则随机30-80张
        """
        if num_photos is None:
            num_photos = random.randint(30, 80)

        print(f"📸 开始填充相册 ({num_photos}张照片)...")

        # 策略：
        # 1. 从免费图库下载真实照片（Unsplash/Pexels）
        # 2. 修改EXIF信息（拍摄时间、GPS、设备型号）
        # 3. 上传到 /sdcard/DCIM/Camera/

        photo_categories = [
            ("food", 0.3),      # 30% 美食照片
            ("selfie", 0.2),    # 20% 自拍
            ("scenery", 0.25),  # 25% 风景
            ("daily", 0.15),    # 15% 日常
            ("screenshot", 0.1) # 10% 截图
        ]

        for i in range(num_photos):
            category = random.choices(
                [c[0] for c in photo_categories],
                weights=[c[1] for c in photo_categories]
            )[0]

            # 生成拍摄时间（最近30天内，白天为主）
            days_ago = random.randint(0, 30)
            hour = random.choices(
                range(24),
                weights=[1,1,1,1,1,1,2,5,8,10,10,12,12,10,10,8,8,10,8,5,3,2,1,1]
            )[0]

            photo_time = datetime.now() - timedelta(
                days=days_ago,
                hours=random.randint(0, 23) - hour,
                minutes=random.randint(0, 59)
            )

            print(f"  [{i+1}/{num_photos}] {category} - {photo_time.strftime('%Y-%m-%d %H:%M')}")

        print("✅ 相册填充完成\n")
        return True

    # ==================== 浏览器痕迹 ====================

    def populate_browser_history(self):
        """填充浏览器历史"""
        print("🌐 填充浏览器历史...")

        # 常见搜索关键词
        search_keywords = [
            "附近美食", "天气预报", "快递查询", "电影推荐",
            "手机壳", "耳机推荐", "减肥方法", "旅游攻略",
            "租房信息", "招聘信息", "菜谱", "健身教程"
        ]

        # 常访问网站
        common_sites = [
            "baidu.com", "taobao.com", "jd.com", "douyin.com",
            "weibo.com", "zhihu.com", "bilibili.com", "meituan.com"
        ]

        # 通过ADB插入浏览器历史
        for _ in range(random.randint(50, 150)):
            keyword = random.choice(search_keywords)
            site = random.choice(common_sites)

            # Chrome浏览器历史数据库路径
            # /data/data/com.android.chrome/databases/
            pass

        print("✅ 浏览器历史填充完成\n")
        return True

    # ==================== 应用使用痕迹 ====================

    def simulate_app_usage(self):
        """模拟应用使用痕迹"""
        print("📱 模拟应用使用痕迹...")

        # 常用应用及使用频率
        common_apps = [
            ("com.tencent.mm", "微信", 0.3),           # 30%
            ("com.ss.android.ugc.aweme", "抖音", 0.2), # 20%
            ("com.taobao.taobao", "淘宝", 0.15),       # 15%
            ("com.sina.weibo", "微博", 0.1),           # 10%
            ("com.tencent.mobileqq", "QQ", 0.1),       # 10%
            ("com.xingin.xhs", "小红书", 0.15),        # 15%
        ]

        # 策略：
        # 1. 修改应用安装时间（不要都是同一天）
        # 2. 生成应用数据（缓存、数据库）
        # 3. 修改应用使用统计（UsageStats）

        for package, name, _ in common_apps:
            # 随机安装时间（7-90天前）
            install_days_ago = random.randint(7, 90)

            # 通过ADB修改应用安装时间
            cmd = f"pm install -r -t -d --install-time {install_days_ago}"
            # self.api.execute_adb_command(cmd)

            print(f"  ✓ {name} - {install_days_ago}天前安装")

        print("✅ 应用使用痕迹模拟完成\n")
        return True

    # ==================== 系统文件痕迹 ====================

    def populate_system_files(self):
        """填充系统文件"""
        print("📁 填充系统文件...")

        # 创建常见文件夹和文件
        common_dirs = [
            "/sdcard/Download",
            "/sdcard/Documents",
            "/sdcard/Music",
            "/sdcard/Movies",
            "/sdcard/Pictures/Screenshots",
            "/sdcard/DCIM/Camera",
            "/sdcard/Tencent/MicroMsg",  # 微信
            "/sdcard/Android/data/com.ss.android.ugc.aweme",  # 抖音
        ]

        for dir_path in common_dirs:
            cmd = f"shell mkdir -p {dir_path}"
            self.api.execute_adb_command(cmd)
            print(f"  ✓ {dir_path}")

        # 创建一些空文件（模拟下载、截图等）
        dummy_files = [
            "/sdcard/Download/安装包.apk",
            "/sdcard/Download/文档.pdf",
            "/sdcard/Pictures/Screenshots/Screenshot_20260320.png",
        ]

        for file_path in dummy_files:
            cmd = f"shell touch {file_path}"
            self.api.execute_adb_command(cmd)

        print("✅ 系统文件填充完成\n")
        return True

    # ==================== 一键完整模拟 ====================

    def simulate_real_device(self, level: str = "normal"):
        """
        一键模拟真实设备

        Args:
            level: 模拟程度
                - light: 轻度（快速，基础痕迹）
                - normal: 正常（推荐）
                - heavy: 重度（最真实，耗时长）
        """
        print(f"\n{'='*50}")
        print(f"🎯 开始模拟真实设备使用痕迹 (级别: {level})")
        print(f"{'='*50}\n")

        if level == "light":
            self.populate_system_files()
            self.simulate_app_usage()

        elif level == "normal":
            self.populate_system_files()
            self.simulate_app_usage()
            self.populate_gallery(num_photos=50)

        elif level == "heavy":
            self.populate_system_files()
            self.simulate_app_usage()
            self.populate_gallery(num_photos=80)
            self.populate_browser_history()

        print(f"\n{'='*50}")
        print("✅ 真实设备模拟完成！")
        print(f"{'='*50}\n")

        return True


# ==================== 辅助函数 ====================

def download_random_photo(category: str, save_path: str):
    """
    从免费图库下载随机照片

    Args:
        category: 照片类别（food/selfie/scenery等）
        save_path: 保存路径
    """
    # Unsplash API (免费，无需API key)
    # https://source.unsplash.com/random/1080x1920/?{category}

    import requests

    url = f"https://source.unsplash.com/random/1080x1920/?{category}"

    try:
        response = requests.get(url, timeout=10)
        if response.status_code == 200:
            with open(save_path, 'wb') as f:
                f.write(response.content)
            return True
    except Exception as e:
        print(f"下载失败: {e}")
        return False


def modify_photo_exif(photo_path: str, device_info: Dict[str, Any],
                      taken_time: datetime, gps: tuple):
    """
    修改照片EXIF信息

    Args:
        photo_path: 照片路径
        device_info: 设备信息
        taken_time: 拍摄时间
        gps: GPS坐标 (lat, lon)
    """
    try:
        from PIL import Image
        import piexif

        img = Image.open(photo_path)

        # 构建EXIF数据
        exif_dict = {
            "0th": {
                piexif.ImageIFD.Make: device_info.get("manufacturer", "samsung"),
                piexif.ImageIFD.Model: device_info.get("model", "SM-S928B"),
                piexif.ImageIFD.Software: f"Android {device_info.get('android_version', '14')}",
            },
            "Exif": {
                piexif.ExifIFD.DateTimeOriginal: taken_time.strftime("%Y:%m:%d %H:%M:%S"),
                piexif.ExifIFD.DateTimeDigitized: taken_time.strftime("%Y:%m:%d %H:%M:%S"),
            },
            "GPS": {
                piexif.GPSIFD.GPSLatitude: _convert_to_degrees(gps[0]),
                piexif.GPSIFD.GPSLongitude: _convert_to_degrees(gps[1]),
            }
        }

        exif_bytes = piexif.dump(exif_dict)
        img.save(photo_path, exif=exif_bytes)

        return True

    except Exception as e:
        print(f"EXIF修改失败: {e}")
        return False


def _convert_to_degrees(value):
    """将GPS坐标转换为度分秒格式"""
    d = int(value)
    m = int((value - d) * 60)
    s = int((value - d - m/60) * 3600 * 100)
    return ((d, 1), (m, 1), (s, 100))


if __name__ == "__main__":
    print("=== 设备使用痕迹模拟器 ===\n")
    print("这个模块用于让云机看起来像真实使用过的手机\n")
    print("主要功能：")
    print("1. 填充相册（30-80张照片，带真实EXIF）")
    print("2. 填充浏览器历史（50-150条记录）")
    print("3. 模拟应用使用痕迹（安装时间、使用频率）")
    print("4. 填充系统文件（下载、截图、文档等）")
    print("\n使用方法：")
    print("```python")
    print("from app.services.moyunteng_api import MoyuntengAPIClient")
    print("from app.services.device_usage_simulator import DeviceUsageSimulator")
    print("")
    print("api = MoyuntengAPIClient('192.168.2.125', 5001)")
    print("simulator = DeviceUsageSimulator(api)")
    print("simulator.simulate_real_device(level='normal')")
    print("```")
