"""MOMO 유틸리티 (밥추천·날씨 등) 카테고리: 슬래시 명령어와 그 기능(버튼·모달·헬퍼)을 한 파일에 둡니다."""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

__all__ = [
    'MEAL_MENU_LIST',
    'WEATHER_CODE_MAP',
    'KOREA_CITY_COORDS',
    'recommend_meal',
    'check_weather',
]


# =====================================================================
# 기능 코드: 유틸리티 (밥추천·날씨 등) 버튼·모달·헬퍼
# =====================================================================
# 🍽️ 확장된 밥추천 메뉴 리스트
MEAL_MENU_LIST = {
    "한식": [
        "제육볶음", "김치찌개", "된장찌개", "순두부찌개", "불고기백반",
        "갈비탕", "닭갈비", "삼겹살", "오징어볶음", "고등어구이",
        "비빔밥", "돌솥비빔밥", "콩나물국밥", "보쌈", "족발",
        "떡갈비", "청국장", "부대찌개", "낙지볶음", "간장게장",
        "닭볶음탕", "찜닭", "김치볶음밥", "계란말이백반", "갈치조림"
    ],
    "중식": [
        "짜장면", "짬뽕", "탕수육", "볶음밥", "마라탕",
        "마라샹궈", "양꼬치", "깐풍기", "유린기", "고추잡채",
        "울면", "잡채밥", "마파두부덮밥", "꿔바로우", "멘보샤"
    ],
    "일식": [
        "돈까스", "치즈돈까스", "카레라이스", "규동", "가츠동",
        "사케동", "텐동", "라멘", "우동", "소바",
        "초밥", "타코야끼", "오코노미야끼", "야키소바", "에비동"
    ],
    "양식": [
        "알리오올리오", "토마토파스타", "크림파스타", "로제파스타", "피자",
        "함박스테이크", "스테이크", "리조또", "필라프", "수제버거",
        "치킨버거", "샌드위치", "타코", "퀘사디아", "오믈렛"
    ],
    "분식/야식": [
        "떡볶이", "로제떡볶이", "라볶이", "순대", "튀김",
        "김밥", "참치김밥", "치즈라면", "만두", "닭강정",
        "양념치킨", "후라이드치킨", "간장치킨", "뿌링클/시즈닝치킨", "곱창/막창"
    ],
    "국밥/찌개": [
        "돼지국밥", "소머리국밥", "순대국밥", "뼈해장국", "선지해장국",
        "황태해장국", "추어탕", "육개장", "갈비찜", "아귀찜"
    ],
    "면요리": [
        "잔치국수", "비빔국수", "칼국수", "들기름막국수", "물냉면",
        "비빔냉면", "쌀국수", "팟타이", "콩국수", "마제소바"
    ],
    "카페/간단식": [
        "토스트", "베이글 & 크림치즈", "크로플", "샐러드볼", "포케",
        "주먹밥", "시리얼/요거트볼", "핫도그", "에그마요 샌드위치", "컵밥"
    ]
}

WEATHER_CODE_MAP = {
    0: "맑음",
    1: "대체로 맑음",
    2: "구름 조금",
    3: "흐림",
    45: "안개",
    48: "착빙 안개",
    51: "약한 이슬비",
    53: "보통 이슬비",
    55: "강한 이슬비",
    56: "약한 어는 이슬비",
    57: "강한 어는 이슬비",
    61: "약한 비",
    63: "보통 비",
    65: "강한 비",
    66: "약한 어는 비",
    67: "강한 어는 비",
    71: "약한 눈",
    73: "보통 눈",
    75: "강한 눈",
    77: "싸락눈",
    80: "약한 소나기",
    81: "보통 소나기",
    82: "강한 소나기",
    85: "약한 눈보라/소낙눈",
    86: "강한 눈보라/소낙눈",
    95: "뇌우",
    96: "약한 우박을 동반한 뇌우",
    99: "강한 우박을 동반한 뇌우",
}






















# 🍽️ [밥추천 명령어]

KOREA_CITY_COORDS = {
    "서울": (37.5665, 126.9780, "대한민국 서울"),
    "부산": (35.1796, 129.0756, "대한민국 부산"),
    "인천": (37.4563, 126.7052, "대한민국 인천"),
    "대구": (35.8714, 128.6014, "대한민국 대구"),
    "대전": (36.3504, 127.3845, "대한민국 대전"),
    "광주": (35.1595, 126.8526, "대한민국 광주"),
    "울산": (35.5384, 129.3114, "대한민국 울산"),
    "세종": (36.4800, 127.2890, "대한민국 세종"),
    "제주": (33.4996, 126.5312, "대한민국 제주"),
    "수원": (37.2636, 127.0286, "대한민국 경기 수원"),
    "성남": (37.4200, 127.1267, "대한민국 경기 성남"),
    "고양": (37.6584, 126.8320, "대한민국 경기 고양"),
    "용인": (37.2411, 127.1776, "대한민국 경기 용인"),
    "부천": (37.5034, 126.7660, "대한민국 경기 부천"),
    "안산": (37.3219, 126.8309, "대한민국 경기 안산"),
    "안양": (37.3943, 126.9568, "대한민국 경기 안양"),
    "남양주": (37.6360, 127.2165, "대한민국 경기 남양주"),
    "화성": (37.1995, 126.8312, "대한민국 경기 화성"),
    "평택": (36.9921, 127.1129, "대한민국 경기 평택"),
    "의정부": (37.7381, 127.0337, "대한민국 경기 의정부"),
    "파주": (37.7599, 126.7802, "대한민국 경기 파주"),
    "김포": (37.6152, 126.7156, "대한민국 경기 김포"),
    "청주": (36.6424, 127.4890, "대한민국 충북 청주"),
    "충주": (36.9910, 127.9259, "대한민국 충북 충주"),
    "천안": (36.8151, 127.1139, "대한민국 충남 천안"),
    "아산": (36.7898, 127.0018, "대한민국 충남 아산"),
    "전주": (35.8242, 127.1480, "대한민국 전북 전주"),
    "익산": (35.9483, 126.9576, "대한민국 전북 익산"),
    "군산": (35.9677, 126.7366, "대한민국 전북 군산"),
    "목포": (34.8118, 126.3922, "대한민국 전남 목포"),
    "여수": (34.7604, 127.6622, "대한민국 전남 여수"),
    "순천": (34.9507, 127.4872, "대한민국 전남 순천"),
    "포항": (36.0190, 129.3435, "대한민국 경북 포항"),
    "구미": (36.1195, 128.3446, "대한민국 경북 구미"),
    "경주": (35.8562, 129.2247, "대한민국 경북 경주"),
    "창원": (35.2281, 128.6811, "대한민국 경남 창원"),
    "김해": (35.2285, 128.8894, "대한민국 경남 김해"),
    "진주": (35.1800, 128.1076, "대한민국 경남 진주"),
    "양산": (35.3350, 129.0372, "대한민국 경남 양산"),
    "춘천": (37.8813, 127.7298, "대한민국 강원 춘천"),
    "원주": (37.3422, 127.9202, "대한민국 강원 원주"),
    "강릉": (37.7519, 128.8761, "대한민국 강원 강릉"),
    "속초": (38.2070, 128.5918, "대한민국 강원 속초"),
    "서귀포": (33.2541, 126.5601, "대한민국 제주 서귀포"),
}


# =====================================================================
# 슬래시 명령어
# =====================================================================

@bot.tree.command(name="밥추천", description="카테고리별 또는 전체 메뉴 중에서 오늘 먹을 밥을 추천합니다.")
@app_commands.describe(카테고리="원하는 음식 카테고리 (비워두면 전체에서 랜덤 추천)")
@app_commands.choices(카테고리=[
    app_commands.Choice(name="🎲 전체 랜덤", value="전체"),
    app_commands.Choice(name="🍚 한식", value="한식"),
    app_commands.Choice(name="🥢 중식", value="중식"),
    app_commands.Choice(name="🍣 일식", value="일식"),
    app_commands.Choice(name="🍝 양식", value="양식"),
    app_commands.Choice(name="🍢 분식/야식", value="분식/야식"),
    app_commands.Choice(name="🍲 국밥/찌개", value="국밥/찌개"),
    app_commands.Choice(name="🍜 면요리", value="면요리"),
    app_commands.Choice(name="🥪 카페/간단식", value="카페/간단식"),
])
async def recommend_meal(interaction: discord.Interaction, 카테고리: Optional[app_commands.Choice[str]] = None):
    selected_cat = 카테고리.value if 카테고리 else "전체"

    if selected_cat == "전체":
        pool = []
        for cat_name, items in MEAL_MENU_LIST.items():
            for menu in items:
                pool.append((cat_name, menu))
        chosen_cat, chosen_menu = random.choice(pool)
        alt_menus = random.sample(
            [m for m in MEAL_MENU_LIST[chosen_cat] if m != chosen_menu],
            k=min(3, len(MEAL_MENU_LIST[chosen_cat]) - 1)
        )
    else:
        items = MEAL_MENU_LIST[selected_cat]
        chosen_cat = selected_cat
        chosen_menu = random.choice(items)
        alt_menus = random.sample(
            [m for m in items if m != chosen_menu],
            k=min(3, len(items) - 1)
        )

    embed = discord.Embed(
        title="🍽️ 오늘의 밥 추천!",
        description=f"**{chosen_menu}** 어떠신가요?",
        color=MOMO_THEME_COLOR,
        timestamp=datetime.now(KST)
    )
    embed.add_field(name="카테고리", value=f"`{chosen_cat}`", inline=True)
    embed.add_field(name="다른 후보", value=", ".join(f"`{m}`" for m in alt_menus) if alt_menus else "없음", inline=True)
    embed.set_footer(text=f"요청자: {interaction.user.display_name} • 총 {sum(len(v) for v in MEAL_MENU_LIST.values())}개 메뉴 등록됨")
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="날씨", description="입력한 지역의 현재 날씨 정보를 조회합니다.")
@app_commands.describe(지역="날씨를 확인할 도시/지역 이름 (예: 서울, 부산, 광주)")
async def check_weather(interaction: discord.Interaction, 지역: str):
    await interaction.response.defer()
    raw_city = 지역.strip()
    if not raw_city:
        await interaction.followup.send("❌ 지역 이름을 입력해 주세요.", ephemeral=True)
        return

    cleaned = raw_city.replace("특별시", "").replace("광역시", "").replace("특별자치시", "").replace("특별자치도", "").strip()
    if cleaned.endswith("시") and len(cleaned) >= 3:
        cleaned = cleaned[:-1]

    try:
        async with aiohttp.ClientSession() as session:
            if cleaned in KOREA_CITY_COORDS:
                lat, lon, display_title = KOREA_CITY_COORDS[cleaned]
            else:
                geo_url = "https://geocoding-api.open-meteo.com/v1/search"
                geo_params = {"name": cleaned or raw_city, "count": 5, "language": "ko", "format": "json"}
                async with session.get(geo_url, params=geo_params, timeout=10) as geo_resp:
                    if geo_resp.status != 200:
                        await interaction.followup.send(f"⚠️ 지역 검색 중 오류가 발생했습니다. (상태 코드: `{geo_resp.status}`)")
                        return
                    geo_data = await geo_resp.json()

                results = geo_data.get("results") or []
                if not results:
                    await interaction.followup.send(f"❌ **`{raw_city}`** 지역을 찾을 수 없습니다. (예: `서울`, `부산`, `광주`, `대구`, `수원`)")
                    return

                place = results[0]
                lat = place["latitude"]
                lon = place["longitude"]
                place_name = place.get("name") or raw_city
                admin1 = place.get("admin1") or ""
                country = place.get("country") or ""
                parts = list(dict.fromkeys(p for p in [country, admin1, place_name] if p))
                display_title = " ".join(parts)

            weather_url = "https://api.open-meteo.com/v1/forecast"
            weather_params = {
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code",
                "timezone": "Asia/Seoul",
            }
            async with session.get(weather_url, params=weather_params, timeout=10) as resp:
                if resp.status != 200:
                    await interaction.followup.send(f"⚠️ 날씨 정보를 불러오는 중 오류가 발생했습니다. (상태 코드: `{resp.status}`)")
                    return
                data = await resp.json()

        current = data.get("current") or {}
        w_code = int(current.get("weather_code", -1))
        weather_desc = WEATHER_CODE_MAP.get(w_code, f"기상 코드 {w_code}")
        temp = current.get("temperature_2m")
        feels_like = current.get("apparent_temperature")
        humidity = current.get("relative_humidity_2m")
        wind_speed = current.get("wind_speed_10m")

        embed = discord.Embed(
            title=f"🌤️ [{display_title or raw_city}] 현재 날씨",
            description=f"**{weather_desc}**",
            color=MOMO_THEME_COLOR,
            timestamp=datetime.now(KST)
        )
        if temp is not None:
            embed.add_field(name="🌡️ 현재 기온", value=f"**{float(temp):.1f}°C**", inline=True)
        if feels_like is not None:
            embed.add_field(name="🤒 체감 온도", value=f"**{float(feels_like):.1f}°C**", inline=True)
        if humidity is not None:
            embed.add_field(name="💧 습도", value=f"**{humidity}%**", inline=True)
        if wind_speed is not None:
            embed.add_field(name="💨 풍속", value=f"**{float(wind_speed):.1f} m/s**", inline=True)
        embed.set_footer(text=f"요청자: {interaction.user.display_name} • Open-Meteo")
        await interaction.followup.send(embed=embed)
    except Exception as e:
        await interaction.followup.send(f"❌ 날씨 조회 중 예외가 발생했습니다: `{e}`")
