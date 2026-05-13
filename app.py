import streamlit as st
import pandas as pd
import json
import re
from google import genai
from google.genai import types
from supabase import create_client, Client

# 1. 초기 설정 및 시크릿 로드
st.set_page_config(page_title="AI 뉴스 자동 저장기", layout="wide")

GEMINI_API_KEY = st.secrets["GEMINI_API_KEY"]
SUPABASE_URL = st.secrets["SUPABASE_URL"]
SUPABASE_KEY = st.secrets["SUPABASE_KEY"]

# 클라이언트 초기화
client = genai.Client(api_key=GEMINI_API_KEY)
supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

# --- 헬퍼 함수: JSON 추출 ---
def extract_json(text):
    try:
        # ```json ... ``` 블록이나 단순 JSON 배열 추출
        match = re.search(r'\[.*\]', text, re.DOTALL)
        if match:
            return json.loads(match.group())
        return None
    except:
        return None

# --- 앱 UI 시작 ---
st.title("🚀 AI 최신 뉴스 검색 & 자동 저장기")

tab1, tab2, tab3 = st.tabs(["🔍 뉴스 검색", "📂 저장된 히스토리", "📊 데이터 통계"])

# --- Tab 1: 뉴스 검색 및 저장 ---
with tab1:
    keyword = st.text_input("검색하고 싶은 뉴스 키워드를 입력하세요 (예: LLM 최신 트렌드)")
    search_btn = st.button("뉴스 검색 및 자동 저장")

    if search_btn and keyword:
        with st.spinner("AI가 구글 검색을 통해 최신 뉴스를 분석 중입니다..."):
            try:
                # 1. Gemini 검색 호출 (Search Tool 사용 시 JSON 모드 불가하므로 프롬프트로 제어)
                prompt = f"""
                '{keyword}'에 대한 최신 뉴스를 딱 2건만 검색해줘.
                응답은 반드시 아래 형식을 지킨 JSON 배열로만 말해줘. 
                절대 URL을 지어내지 말고, 검색 결과에 있는 실제 URL만 사용해.

                형식:
                [
                  {{"title": "기사제목", "source": "언론사", "news_date": "YYYY-MM-DD", "url": "원본URL", "summary": "3줄 이내 요약"}}
                ]
                """
                
                # gemini-2.0-flash가 현재 최신 모델입니다. (2.5는 아직 미출시)
                response = client.models.generate_content(
                    model="gemini-2.0-flash",
                    config=types.GenerateContentConfig(
                        tools=[types.Tool(google_search=types.GoogleSearchRetrieval())],
                        temperature=0.0
                    ),
                    contents=prompt
                )

                # 2. JSON 파싱
                raw_text = response.text
                news_list = extract_json(raw_text)

                if not news_list:
                    st.error("뉴스 데이터를 파싱하는 데 실패했습니다. 다시 시도해 주세요.")
                    st.expander("원본 응답 보기").write(raw_text)
                else:
                    # 3. [URL 환각 방지 로직] Grounding Metadata 활용
                    grounding_chunks = getattr(response.candidates[0].grounding_metadata, 'grounding_chunks', [])
                    
                    final_news = []
                    success_count = 0
                    duplicate_count = 0

                    for item in news_list:
                        # 메타데이터에서 실제 검색된 URI 찾기 (제목 매칭)
                        real_url = item['url']
                        for chunk in grounding_chunks:
                            if chunk.web and item['title'] in chunk.web.title:
                                temp_url = chunk.web.uri
                                # grounding-api-redirect가 포함되지 않은 실제 URL인 경우만 교체
                                if "http" in temp_url and "grounding-api-redirect" not in temp_url:
                                    real_url = temp_url
                                    break
                        
                        item['url'] = real_url
                        item['keyword'] = keyword
                        
                        # 4. Supabase 저장
                        try:
                            supabase.table("news_history").insert(item).execute()
                            success_count += 1
                        except Exception as e:
                            if "23505" in str(e): # UNIQUE constraint violation
                                duplicate_count += 1
                            else:
                                st.error(f"저장 중 오류: {e}")
                        
                        final_news.append(item)

                    # 결과 화면 출력
                    st.success(f"검색 완료! (신규 저장: {success_count}건, 중복 제외: {duplicate_count}건)")
                    
                    for news in final_news:
                        with st.container(border=True):
                            st.subheader(news['title'])
                            st.caption(f"{news['news_date']} | {news['source']}")
                            st.write(news['summary'])
                            st.link_button("기사 원문 보기", news['url'])

            except Exception as e:
                st.error(f"에러가 발생했습니다: {e}")

# --- Tab 2: 저장된 뉴스 보기 ---
with tab2:
    st.header("📂 저장된 뉴스 히스토리")
    try:
        response = supabase.table("news_history").select("*").order("created_at", desc=True).execute()
        df = pd.DataFrame(response.data)
        
        if not df.empty:
            st.dataframe(df[['created_at', 'keyword', 'title', 'source', 'url']], use_container_width=True)
            for idx, row in df.iterrows():
                with st.expander(f"[{row['keyword']}] {row['title']}"):
                    st.write(f"**날짜:** {row['news_date']} | **출처:** {row['source']}")
                    st.write(f"**요약:** {row['summary']}")
                    st.write(f"**URL:** {row['url']}")
        else:
            st.info("아직 저장된 뉴스가 없습니다.")
    except Exception as e:
        st.info("데이터를 불러오는 중입니다...")

# --- Tab 3: 통계 분석 ---
with tab3:
    st.header("📊 검색 통계")
    try:
        response = supabase.table("news_history").select("keyword, created_at").execute()
        stats_df = pd.DataFrame(response.data)
        
        if not stats_df.empty:
            col1, col2 = st.columns(2)
            
            with col1:
                st.subheader("키워드별 검색 빈도")
                keyword_counts = stats_df['keyword'].value_counts()
                st.bar_chart(keyword_counts)
                
            with col2:
                st.subheader("최근 뉴스 수집 현황")
                stats_df['date'] = pd.to_datetime(stats_df['created_at']).dt.date
                date_counts = stats_df.groupby('date').size()
                st.line_chart(date_counts)
        else:
            st.info("통계를 표시할 데이터가 없습니다.")
    except:
        pass