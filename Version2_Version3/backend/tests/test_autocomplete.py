import pytest
from unittest.mock import patch, MagicMock
from main import autocomplete_address
from geocoding_service import autocomplete

@patch("requests.get")
def test_autocomplete_address_logic(mock_get):
    # Mock BAN API response
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "features": [
            {
                "geometry": {
                    "coordinates": [2.357712, 48.855906]
                },
                "properties": {
                    "label": "15 Rue de Rivoli 75004 Paris",
                    "score": 0.97,
                    "city": "Paris",
                    "postcode": "75004"
                }
            }
        ]
    }
    mock_get.return_value = mock_response

    # Test the backend function directly
    results = autocomplete_address(q="15 rue de rivoli", limit=2)
    assert len(results) == 1
    assert results[0].label == "15 Rue de Rivoli 75004 Paris"
    assert results[0].lat == 48.855906
    assert results[0].lon == 2.357712
    assert results[0].city == "Paris"
    assert results[0].postcode == "75004"

@patch("requests.get")
def test_autocomplete_empty_query_logic(mock_get):
    results = autocomplete_address(q="a")
    assert results == []
    mock_get.assert_not_called()


@patch("requests.get")
def test_autocomplete_filters_non_idf(mock_get):
    # Mock BAN API response with one IDF address and one non-IDF address
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "features": [
            {
                "geometry": {"coordinates": [2.357712, 48.855906]},
                "properties": {
                    "label": "15 Rue de Rivoli 75004 Paris",
                    "score": 0.97,
                    "city": "Paris",
                    "postcode": "75004"
                }
            },
            {
                "geometry": {"coordinates": [5.36978, 43.296482]},
                "properties": {
                    "label": "La Canebiere 13001 Marseille",
                    "score": 0.85,
                    "city": "Marseille",
                    "postcode": "13001"
                }
            }
        ]
    }
    mock_get.return_value = mock_response

    results = autocomplete_address(q="rue", limit=5)
    # Marseille (13001) should be filtered out, only Paris (75004) is kept
    assert len(results) == 1
    assert results[0].label == "15 Rue de Rivoli 75004 Paris"


@patch("requests.get")
def test_reverse_geocode_logic(mock_get):
    # Mock reverse geocode response
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "features": [
            {
                "geometry": {"coordinates": [2.357712, 48.855906]},
                "properties": {
                    "label": "15 Rue de Rivoli 75004 Paris",
                    "score": 0.97,
                    "city": "Paris",
                    "postcode": "75004"
                }
            }
        ]
    }
    mock_get.return_value = mock_response

    from main import reverse_geocode_endpoint
    res = reverse_geocode_endpoint(lat=48.855906, lon=2.357712)
    assert res.label == "15 Rue de Rivoli 75004 Paris"
    assert res.lat == 48.855906
    assert res.lon == 2.357712


