import re

def normalize_url(url: str) -> str:
    """Accept URLs copied from shells where query characters were escaped."""
    url = url.strip()
    # Try to extract the first URL starting with http from the text
    match = re.search(r'https?://[^\s]+', url)
    if match:
        url = match.group(0)
    
    url = re.sub(r"\\([?&=/#:])", r"\1", url)
    return url

test_string = "解析失败: 系统错误: <urlopen error unknown url type: 0.25 > 0.25 :8pm G@i.Cu 04/03 oDU:/ 苹果新CEO凭啥是他？ 聊聊“后库克时代”苹果的转型之路！ # 苹果 # iPhone # 特努斯 # 硬件 # AI新星计划  https://v.douyin.com/nizGPeOsUlo/ 复制此链接，打开Dou音搜索，直接观看视频！"
print(f"Extracted: {normalize_url(test_string)}")
