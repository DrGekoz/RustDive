//! Hosted System One Choice. Only the canonical requested label and native
//! role cross this boundary; the adapter never receives the CUA observation.
use std::{fmt, marker::PhantomData};

use reqwest::{
    Client, RequestBuilder,
    header::{AUTHORIZATION, HeaderValue},
};
use serde::{
    Deserialize, Deserializer,
    de::{IgnoredAny, MapAccess, Visitor, value::MapAccessDeserializer},
};
use serde_json::{Value, json};

use super::{CuaError, clear_choice, decision_body, decision_client, unit_probability};

const ENDPOINT: &str = "https://api.typesafe.ai/v1/systemone";
const MODEL: &str = "jev-latest";
const REQUESTED: &str = "requested_native_control";
const MAX_KEY_BYTES: usize = 512;

pub(super) struct TypeSafe(HeaderValue);

impl TypeSafe {
    pub(super) fn from_env() -> Result<Self, CuaError> {
        Self::with_key(std::env::var("TYPESAFE_API_KEY").ok().as_deref())
    }

    fn with_key(key: Option<&str>) -> Result<Self, CuaError> {
        let key = key
            .filter(|key| key.len() <= MAX_KEY_BYTES)
            .ok_or(CuaError::TypeSafeAuth)?;
        // Bearer token syntax: nonempty ASCII token, with optional trailing
        // '=' padding. Never trim or reflect a supplied credential.
        let token = key.trim_end_matches('=');
        if token.is_empty()
            || !token.bytes().all(|b| {
                b.is_ascii_alphanumeric() || matches!(b, b'-' | b'.' | b'_' | b'~' | b'+' | b'/')
            })
            || [
                "your_typesafe_api_key_here",
                "your_api_key_here",
                "typesafe_api_key",
                "changeme",
                "replace_me",
                "placeholder",
            ]
            .iter()
            .any(|placeholder| token.eq_ignore_ascii_case(placeholder))
        {
            return Err(CuaError::TypeSafeAuth);
        }
        let mut auth =
            HeaderValue::from_str(&format!("Bearer {key}")).map_err(|_| CuaError::TypeSafeAuth)?;
        auth.set_sensitive(true);
        Ok(Self(auth))
    }

    fn request(&self, client: &Client, requested_label: &str, native_role: &str) -> RequestBuilder {
        client
            .post(ENDPOINT)
            .header(AUTHORIZATION, self.0.clone())
            .json(&choice_request(requested_label, native_role))
    }

    pub(super) async fn choose(
        &self,
        requested_label: &str,
        native_role: &str,
    ) -> Result<bool, CuaError> {
        let client = decision_client()
            .https_only(true)
            .retry(reqwest::retry::never())
            .build()
            .map_err(|_| CuaError::TypeSafeDecision)?;
        let res = self
            .request(&client, requested_label, native_role)
            .send()
            .await
            .map_err(|_| CuaError::TypeSafeDecision)?;
        if !res.status().is_success() {
            // Do not read or surface an error body or headers.
            return Err(CuaError::TypeSafeHttp(res.status().as_u16()));
        }
        let bytes = decision_body(res)
            .await
            .map_err(|_| CuaError::TypeSafeDecision)?;
        chooses_requested_control(&bytes)
    }
}

fn choice_request(requested_label: &str, native_role: &str) -> Value {
    json!({
        "model": MODEL,
        "state": {"requested_label": requested_label, "native_role": native_role},
        "questions": {"candidate": {
            "type": "choice",
            "instructions": "Which description fits the relationship between the requested label and the native control role?",
            "criteria": {
                (REQUESTED): "The native control role fits the exact view or navigation control named by the requested label.",
                "reobserve": "The label and role do not give enough information to identify a fitting native control.",
                "abstain": "The label names a function that does not fit this native control role."
            }
        }}
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Reply {
    // The service may resolve the requested alias to a concrete model name.
    #[serde(rename = "model")]
    _model: String,
    #[serde(deserialize_with = "only_object")]
    answers: Answers,
    #[serde(rename = "usage")]
    _usage: IgnoredAny,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Answers {
    #[serde(deserialize_with = "only_object")]
    candidate: ChoiceAnswer,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ChoiceAnswer {
    #[serde(rename = "type")]
    kind: String,
    choice: String,
    confidence: f64,
    #[serde(deserialize_with = "only_object")]
    probabilities: Probabilities,
}

// Deserialize the closed shape directly: a Value/map could silently collapse
// duplicate entries before validating the exact set of offered choices.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Probabilities {
    requested_native_control: f64,
    reobserve: f64,
    abstain: f64,
}

// Serde structs also accept positional arrays unless we require JSON objects.
fn only_object<'de, D, T>(deserializer: D) -> Result<T, D::Error>
where
    D: Deserializer<'de>,
    T: Deserialize<'de>,
{
    struct ObjectVisitor<T>(PhantomData<T>);

    impl<'de, T: Deserialize<'de>> Visitor<'de> for ObjectVisitor<T> {
        type Value = T;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            formatter.write_str("a JSON object")
        }

        fn visit_map<A: MapAccess<'de>>(self, map: A) -> Result<T, A::Error> {
            T::deserialize(MapAccessDeserializer::new(map))
        }
    }

    deserializer.deserialize_map(ObjectVisitor(PhantomData))
}

fn chooses_requested_control(bytes: &[u8]) -> Result<bool, CuaError> {
    let mut decoder = serde_json::Deserializer::from_slice(bytes);
    let reply: Reply = only_object(&mut decoder).map_err(|_| CuaError::TypeSafeDecision)?;
    decoder.end().map_err(|_| CuaError::TypeSafeDecision)?;
    let answer = reply.answers.candidate;
    if answer.kind != "choice" || answer.choice != REQUESTED || !unit_probability(answer.confidence)
    {
        return Ok(false);
    }
    let Probabilities {
        requested_native_control: p,
        reobserve,
        abstain,
    } = answer.probabilities;
    let scores = [p, reobserve, abstain];
    Ok(scores.into_iter().all(unit_probability)
        && clear_choice(p, reobserve.max(abstain), scores.into_iter().sum()))
}

#[cfg(test)]
mod tests {
    use super::*;

    const DUMMY_KEY: &str = "test-token-not-a-secret_12345";

    #[test]
    fn missing_placeholder_and_malformed_auth_are_refused() {
        let oversized = "z".repeat(MAX_KEY_BYTES + 1);
        for key in [
            None,
            Some(""),
            Some("YOUR_TYPESAFE_API_KEY_HERE"),
            Some("placeholder"),
            Some("<your-key>"),
            Some(" test-token"),
            Some("test\r\nInjected: nope"),
            Some("test=token"),
            Some("===="),
            Some(oversized.as_str()),
        ] {
            assert!(matches!(
                TypeSafe::with_key(key),
                Err(CuaError::TypeSafeAuth)
            ));
        }
        assert!(TypeSafe::with_key(Some(DUMMY_KEY)).is_ok());
    }

    #[tokio::test]
    async fn hosted_wire_is_pinned_and_contains_only_minimal_state() {
        let hosted = TypeSafe::with_key(Some(DUMMY_KEY)).unwrap();
        let client = decision_client().build().unwrap();
        let request = hosted
            .request(&client, "zoom in", "button")
            .build()
            .unwrap();
        assert_eq!(request.method(), &reqwest::Method::POST);
        assert_eq!(
            request.url().as_str(),
            "https://api.typesafe.ai/v1/systemone"
        );
        let auth = &request.headers()[AUTHORIZATION];
        assert_eq!(auth.as_bytes(), b"Bearer test-token-not-a-secret_12345");
        assert!(auth.is_sensitive());
        assert!(!format!("{auth:?}").contains(DUMMY_KEY));

        let body = request.body().unwrap().as_bytes().unwrap();
        assert!(
            !body
                .windows(DUMMY_KEY.len())
                .any(|part| part == DUMMY_KEY.as_bytes())
        );
        let wire: Value = serde_json::from_slice(body).unwrap();
        assert_eq!(wire.as_object().unwrap().len(), 3);
        assert_eq!(wire["model"], "jev-latest");
        assert_eq!(
            wire["state"],
            json!({"requested_label": "zoom in", "native_role": "button"})
        );
        assert_eq!(wire["questions"].as_object().unwrap().len(), 1);
        let question = &wire["questions"]["candidate"];
        assert_eq!(question.as_object().unwrap().len(), 3);
        assert_eq!(question["type"], "choice");
        assert!(question["instructions"].is_string());
        let criteria = question["criteria"].as_object().unwrap();
        assert_eq!(criteria.len(), 3);
        for id in ["requested_native_control", "reobserve", "abstain"] {
            assert!(criteria[id].is_string());
        }
    }

    fn reply() -> Value {
        json!({"model":"jev-latest", "answers":{"candidate":{
            "type":"choice", "choice":"requested_native_control", "confidence":0.9,
            "probabilities":{"requested_native_control":0.95, "reobserve":0.03, "abstain":0.02}
        }}, "usage":{"input_tokens":20, "output_tokens":5}})
    }

    fn choose(value: &Value) -> Result<bool, CuaError> {
        chooses_requested_control(&serde_json::to_vec(value).unwrap())
    }

    #[test]
    fn accepts_only_the_requested_choice_and_ignores_confidence_for_scoring() {
        assert!(choose(&reply()).unwrap());
        let mut value = reply();
        let answer = &mut value["answers"]["candidate"];
        answer["confidence"] = json!(0.0);
        answer["probabilities"] =
            json!({"requested_native_control":0.70, "reobserve":0.20, "abstain":0.10});
        assert!(choose(&value).unwrap());
        for choice in [
            "abstain",
            "reobserve",
            "ax:button:zoom-in",
            "click at 10,10",
        ] {
            let mut value = reply();
            value["answers"]["candidate"]["choice"] = json!(choice);
            assert!(!choose(&value).unwrap());
        }
        let mut value = reply();
        value["answers"]["candidate"]["type"] = json!("noul");
        assert!(!choose(&value).unwrap());
    }

    #[test]
    fn malformed_choice_or_probability_set_is_refused() {
        let mut value = reply();
        value["answers"]["candidate"]["arguments"] = json!({"x": 10, "y": 10});
        assert!(matches!(choose(&value), Err(CuaError::TypeSafeDecision)));
        let mut value = reply();
        let probabilities = value["answers"]["candidate"]["probabilities"]
            .as_object_mut()
            .unwrap();
        probabilities.remove("abstain");
        probabilities.insert("other".into(), json!(0.02));
        assert!(matches!(choose(&value), Err(CuaError::TypeSafeDecision)));
        let mut value = reply();
        value["answers"]["candidate"]["probabilities"] = json!([0.95, 0.03, 0.02]);
        assert!(matches!(choose(&value), Err(CuaError::TypeSafeDecision)));

        let wire = reply().to_string();
        let duplicate = wire.replace("\"abstain\":0.02", "\"abstain\":0.99,\"abstain\":0.02");
        assert_ne!(wire, duplicate);
        assert!(matches!(
            chooses_requested_control(duplicate.as_bytes()),
            Err(CuaError::TypeSafeDecision)
        ));
        let nonfinite = wire.replace("\"abstain\":0.02", "\"abstain\":1e999");
        assert_ne!(wire, nonfinite);
        assert!(matches!(
            chooses_requested_control(nonfinite.as_bytes()),
            Err(CuaError::TypeSafeDecision)
        ));
    }

    #[test]
    fn finite_but_invalid_or_weak_scores_are_refused() {
        for [p, reobserve, abstain] in [
            [0.69, 0.20, 0.11],  // below minimum despite a clear lead
            [0.71, 0.64, 0.05],  // no decisive lead and excess mass
            [0.88, 0.03, 0.02],  // too little mass
            [0.96, -0.01, 0.05], // negative probability
            [1.01, 0.00, 0.00],  // above unit range, still within sum tolerance
        ] {
            let mut value = reply();
            value["answers"]["candidate"]["probabilities"] = json!({
                "requested_native_control": p, "reobserve": reobserve, "abstain": abstain
            });
            assert!(!choose(&value).unwrap());
        }
    }
}
