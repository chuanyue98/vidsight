import os
import pytest
from fastapi.testclient import TestClient
from unittest.mock import patch, MagicMock
from pathlib import Path

# Set environment variable for test database before importing the app
os.environ["VIDSIGHT_DB_PATH"] = "test_library.db"

import web.app
from web.app import app, init_db

@pytest.fixture(autouse=True)
def setup_test_db():
    # Re-initialize with test path just in case
    init_db()
    yield
    # Cleanup
    if os.path.exists("test_library.db"):
        os.remove("test_library.db")

client = TestClient(app)

def test_get_analyses_empty():
    response = client.get("/api/analyses")
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 0
    assert data["items"] == []

def test_analyze_mock():
    mock_payload = {
        "video": {
            "bvid": "BV123",
            "title": "Test Video",
            "owner": "Tester",
            "description": "Desc",
            "source_url": "https://www.bilibili.com/video/BV123",
            "embed_url": "https://player.bilibili.com/player.html?bvid=BV123",
            "source": "bilibili",
            "pic": "http://example.com/pic.jpg",
            "duration": 120
        },
        "transcript": {
            "plain_text": "Hello World",
            "timestamped_text": "[00:00] Hello World",
            "lines": [{"start": 0, "end": 1, "text": "Hello World"}]
        },
        "summary": {
            "title": "Summary", 
            "overview": "Overview",
            "key_points": ["Point 1"],
            "chapter_outline": [],
            "keywords": ["test"],
            "mode": "llm"
        }
    }
    
    with patch("web.app.prepare_video_content", return_value=mock_payload):
        response = client.post("/api/analyze", json={"url": "https://www.bilibili.com/video/BV123"})
        assert response.status_code == 200
        assert response.json()["video"]["bvid"] == "BV123"
        
        # Verify it was saved to DB
        resp_list = client.get("/api/analyses")
        assert resp_list.json()["total"] == 1
        assert resp_list.json()["items"][0]["id"] == "BV123"
        assert resp_list.json()["items"][0]["title"] == "Test Video"

def test_get_analysis_detail():
    # Insert a dummy record directly to test retrieval
    mock_payload = {
        "video": {
            "bvid": "BV456",
            "title": "Detail Test",
            "owner": "Tester",
            "description": "Desc",
            "source_url": "url",
            "embed_url": "embed",
            "source": "bilibili"
        },
        "transcript": {
            "plain_text": "Content",
            "timestamped_text": "[00:00] Content",
            "lines": []
        },
        "summary": {"title": "Summary", "overview": "Overview"}
    }
    
    with patch("web.app.prepare_video_content", return_value=mock_payload):
        client.post("/api/analyze", json={"url": "https://www.bilibili.com/video/BV456"})
    
    response = client.get("/api/analyses/BV456")
    assert response.status_code == 200
    assert response.json()["video"]["title"] == "Detail Test"
    assert response.json()["transcript"]["plain_text"] == "Content"

def test_delete_analysis():
    # Insert then delete
    mock_payload = {
        "video": {
            "bvid": "BV789",
            "title": "To Delete",
            "owner": "Tester",
            "description": "Desc",
            "source_url": "url",
            "embed_url": "embed",
            "source": "bilibili"
        },
        "transcript": {"plain_text": "X", "timestamped_text": "X", "lines": []},
        "summary": {"title": "X", "overview": "X"}
    }
    
    with patch("web.app.prepare_video_content", return_value=mock_payload):
        client.post("/api/analyze", json={"url": "https://www.bilibili.com/video/BV789"})
    
    # Verify exists
    assert client.get("/api/analyses/BV789").status_code == 200
    
    # Delete
    response = client.delete("/api/analyses/BV789")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    
    # Verify gone
    assert client.get("/api/analyses/BV789").status_code == 404
