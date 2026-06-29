import pytest
from unittest.mock import patch, MagicMock
from traffic_service import clean_html, extract_messages, get_traffic_reports


def test_clean_html():
    assert clean_html("<p>Hello <br/>World &amp; travelers</p>") == "Hello \nWorld & travelers"
    assert clean_html("Simple text") == "Simple text"
    assert clean_html("") == ""


def test_extract_messages():
    disruption = {
        "messages": [
            {"text": "Titre incident", "channel": {"name": "titre"}},
            {"text": "<p>Detail incident</p>", "channel": {"name": "moteur"}}
        ]
    }
    title, detail = extract_messages(disruption)
    assert title == "Titre incident"
    assert detail == "Detail incident"


@patch("requests.get")
def test_get_traffic_reports(mock_get):
    # Mock data showing one metro disruption and one RER disruption
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "disruptions": [
            {
                "id": "disp-metro-1",
                "status": "active",
                "cause": "incident",
                "severity": {
                    "name": "perturbée",
                    "effect": "SIGNIFICANT_DELAYS",
                    "color": "#EF662F",
                    "priority": 30
                },
                "messages": [
                    {"text": "Incident M1", "channel": {"name": "titre"}},
                    {"text": "Détails incident M1", "channel": {"name": "moteur"}}
                ],
                "impacted_objects": [
                    {
                        "pt_object": {
                            "id": "line:IDFM:C01371",
                            "name": "RATP Métro 1",
                            "embedded_type": "line"
                        }
                    }
                ]
            },
            {
                "id": "disp-rer-a",
                "status": "active",
                "cause": "travaux",
                "severity": {
                    "name": "perturbée",
                    "effect": "SIGNIFICANT_DELAYS",
                    "color": "#EF662F",
                    "priority": 30
                },
                "messages": [
                    {"text": "Incident RER A", "channel": {"name": "titre"}}
                ],
                "impacted_objects": [
                    {
                        "pt_object": {
                            "id": "line:IDFM:C01727",
                            "name": "RER A",
                            "embedded_type": "line"
                        }
                    }
                ]
            }
        ]
    }
    mock_get.return_value = mock_response

    # Mock graph data: line 1 is in metro network, but RER A (IDFM:C01727) is not
    mock_graph_data = {
        "routes": MagicMock(),
        "stops": MagicMock()
    }
    # Set return values for unique routes
    mock_graph_data["routes"].unique.return_value = ["IDFM:C01371"] # Only Line 1 is a metro route
    
    # We will simulate the pandas DataFrame behavior:
    # unique() returns a list of unique values
    # set_index() behaves like pandas DataFrame indexer
    mock_routes_df = MagicMock()
    mock_routes_df["route_id"].unique.return_value = ["IDFM:C01371"]
    
    mock_series = MagicMock()
    mock_series.astype.return_value.to_dict.return_value = {"IDFM:C01371": "1"}
    mock_routes_df.set_index.return_value.__getitem__.return_value = mock_series
    
    mock_stops_df = MagicMock()
    mock_stops_df["stop_id"].unique.return_value = ["IDFM:73626"]
    
    graph_data = {
        "routes": mock_routes_df,
        "stops": mock_stops_df
    }

    # Call service
    reports = get_traffic_reports(graph_data)

    # Verify that only the metro disruption is returned
    assert len(reports) == 1
    report = reports[0]
    assert report["id"] == "disp-metro-1"
    assert report["title"] == "Incident M1"
    assert report["detail"] == "Détails incident M1"
    assert len(report["impacted_objects"]) == 1
    assert report["impacted_objects"][0]["name"] == "1"
    assert report["impacted_objects"][0]["type"] == "line"
