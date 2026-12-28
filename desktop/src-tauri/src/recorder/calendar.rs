//! "Your meeting is starting — record it?" from the Mac's own calendar (EventKit). OPT-IN: nothing
//! here runs, and macOS is never asked for calendar access, until the person turns it on in
//! Settings › Calls. Then, once a minute, the events starting about now are read ON THIS MAC and a
//! meeting that looks like a call (other people invited, or a video-meeting link) is offered once,
//! with its title and attendees prefilled. Nothing is recorded until the person clicks Record.
//!
//! Only the event's title, start and attendee NAMES are read; nothing is stored or sent anywhere.

use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct Meeting {
    pub id: String,
    pub title: String,
    /// seconds since the epoch
    pub starts_at: i64,
    pub attendees: Vec<String>,
}

/// The calendar event a recording started inside of (kept in the session record). INVITED IS NOT
/// ATTENDED: the engine uses the names as candidates for a voice and as a ceiling on how many voices
/// to expect, and the event's start to say that a recording began late.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct CalendarEvent {
    pub title: String,
    /// seconds since the epoch
    pub starts_at: i64,
    pub ends_at: i64,
    pub invited: Vec<String>,
}

#[derive(Clone, Debug)]
pub struct EventFacts {
    pub id: String,
    pub title: String,
    pub starts_at: i64,
    pub ends_at: i64,
    pub all_day: bool,
    /// attendees other than the person themself
    pub others: Vec<String>,
    /// location / URL / notes, lowercased, for the video-link check
    pub where_text: String,
}

/// Video-meeting hosts, matched in the event's location / URL / notes ("https://meet.…/abc").
const LINKS: [&str; 6] = ["zoom.us/", "://meet.", "://teams.", "webex.com/", "whereby.com/", "/j/"];

/// The events worth offering at `now`: starting from 2 minutes ago to 90 seconds ahead, not all-day,
/// with someone else invited or a video-meeting link, and not offered before.
pub fn to_offer(events: &[EventFacts], now: i64, offered: &std::collections::HashSet<String>) -> Vec<Meeting> {
    events
        .iter()
        .filter(|e| !e.all_day)
        .filter(|e| e.starts_at >= now - 120 && e.starts_at <= now + 90)
        .filter(|e| !e.others.is_empty() || LINKS.iter().any(|l| e.where_text.contains(l)))
        .filter(|e| !offered.contains(&e.id))
        .map(|e| Meeting {
            id: e.id.clone(),
            title: e.title.trim().chars().take(140).collect(),
            starts_at: e.starts_at,
            attendees: e.others.iter().take(30).cloned().collect(),
        })
        .collect()
}

/// The event the recording that starts at `now` belongs to: not all-day, already started (or about
/// to, within 90 s) and not over, with someone else invited or a video link. Several: the one that
/// started last (a meeting is rarely booked inside a longer block), then the one with most invitees.
pub fn meeting_at(events: &[EventFacts], now: i64) -> Option<CalendarEvent> {
    events
        .iter()
        .filter(|e| !e.all_day)
        .filter(|e| e.starts_at <= now + 90 && e.ends_at > now)
        .filter(|e| !e.others.is_empty() || LINKS.iter().any(|l| e.where_text.contains(l)))
        .max_by_key(|e| (e.starts_at, e.others.len()))
        .map(|e| CalendarEvent {
            title: e.title.trim().chars().filter(|c| !c.is_control()).take(140).collect(),
            starts_at: e.starts_at,
            ends_at: e.ends_at,
            invited: e.others.iter().take(60).cloned().collect(),
        })
}

/// "granted" | "denied" | "restricted" | "not_determined" | "write_only" | "unknown"
#[cfg(target_os = "macos")]
pub fn access() -> &'static str {
    use objc2_event_kit::{EKAuthorizationStatus, EKEntityType, EKEventStore};
    let st = unsafe { EKEventStore::authorizationStatusForEntityType(EKEntityType::Event) };
    match st.0 {
        0 => "not_determined",
        1 => "restricted",
        2 => "denied",
        3 => "granted",
        4 => "write_only",
        _ => {
            let _ = EKAuthorizationStatus::NotDetermined;
            "unknown"
        }
    }
}

#[cfg(not(target_os = "macos"))]
pub fn access() -> &'static str {
    "unknown"
}

/// Ask macOS for calendar access (full access to events: reading is all this needs, but read-only
/// access does not exist for events). Shows the prompt once.
#[cfg(target_os = "macos")]
pub fn request_access() {
    use block2::RcBlock;
    use objc2::runtime::Bool;
    use objc2_event_kit::EKEventStore;
    use objc2_foundation::NSError;
    let store = unsafe { EKEventStore::new() };
    let block = RcBlock::new(|_ok: Bool, _err: *mut NSError| {});
    unsafe { store.requestFullAccessToEventsWithCompletion(RcBlock::as_ptr(&block)) };
}

#[cfg(not(target_os = "macos"))]
pub fn request_access() {}

/// The events from 3 minutes ago to 3 minutes ahead, in every calendar.
pub fn events_now(now: i64) -> Vec<EventFacts> {
    events_between(now - 180, now + 180)
}

/// The events that could contain `now`: started up to 12 hours ago, or starting within 3 minutes.
pub fn events_overlapping(now: i64) -> Vec<EventFacts> {
    events_between(now - 12 * 3600, now + 180)
}

#[cfg(target_os = "macos")]
fn events_between(from: i64, to: i64) -> Vec<EventFacts> {
    use objc2_event_kit::EKEventStore;
    use objc2_foundation::NSDate;
    if access() != "granted" {
        return Vec::new();
    }
    let mut out = Vec::new();
    unsafe {
        let store = EKEventStore::new();
        let start = NSDate::dateWithTimeIntervalSince1970(from as f64);
        let end = NSDate::dateWithTimeIntervalSince1970(to as f64);
        let pred = store.predicateForEventsWithStartDate_endDate_calendars(&start, &end, None);
        let events = store.eventsMatchingPredicate(&pred);
        for ev in events.iter() {
            let id = ev.eventIdentifier().map(|s| s.to_string()).unwrap_or_default();
            if id.is_empty() {
                continue;
            }
            let mut others = Vec::new();
            if let Some(att) = ev.attendees() {
                for p in att.iter() {
                    if p.isCurrentUser() {
                        continue;
                    }
                    if let Some(n) = p.name() {
                        let n = n.to_string();
                        if !n.trim().is_empty() {
                            others.push(n.trim().to_string());
                        }
                    }
                }
            }
            let mut where_text = String::new();
            if let Some(l) = ev.location() {
                where_text.push_str(&l.to_string());
            }
            if let Some(u) = ev.URL().and_then(|u| u.absoluteString()) {
                where_text.push(' ');
                where_text.push_str(&u.to_string());
            }
            if let Some(n) = ev.notes() {
                where_text.push(' ');
                where_text.push_str(&n.to_string().chars().take(4000).collect::<String>());
            }
            out.push(EventFacts {
                id,
                title: ev.title().to_string(),
                starts_at: ev.startDate().timeIntervalSince1970() as i64,
                ends_at: ev.endDate().timeIntervalSince1970() as i64,
                all_day: ev.isAllDay(),
                others,
                where_text: where_text.to_lowercase(),
            });
        }
    }
    out
}

#[cfg(not(target_os = "macos"))]
fn events_between(_from: i64, _to: i64) -> Vec<EventFacts> {
    Vec::new()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashSet;

    fn ev(id: &str, start: i64, others: &[&str], where_text: &str, all_day: bool) -> EventFacts {
        EventFacts {
            id: id.into(),
            title: format!("{id} call"),
            starts_at: start,
            ends_at: start + 3600,
            all_day,
            others: others.iter().map(|s| s.to_string()).collect(),
            where_text: where_text.into(),
        }
    }

    #[test]
    fn finds_the_meeting_a_recording_started_inside_of() {
        let now = 1_000_000;
        let mut late = ev("harbor", now - 720, &["Dana Kline", "Marcus Webb"], "", false);
        late.ends_at = now + 2400;
        let mut block = ev("focus-block", now - 3000, &["Team"], "", false);
        block.ends_at = now + 3000;
        let mut over = ev("earlier", now - 5000, &["Sam Ortiz"], "", false);
        over.ends_at = now - 60;
        let events = vec![block, late, over, ev("holiday", now - 100, &["All"], "", true)];
        let got = meeting_at(&events, now).unwrap();
        assert_eq!(got.title, "harbor call");
        assert_eq!(got.starts_at, now - 720);
        assert_eq!(got.invited, vec!["Dana Kline".to_string(), "Marcus Webb".to_string()]);
        assert!(meeting_at(&[ev("solo", now, &[], "desk", false)], now).is_none());
        assert!(meeting_at(&[], now).is_none());
    }

    #[test]
    fn offers_calls_starting_now_once() {
        let now = 1_000_000;
        let events = vec![
            ev("harbor", now + 30, &["Dana Kline"], "", false),
            ev("solo-focus", now, &[], "desk", false),
            ev("zoom-only", now - 60, &[], "https://zoom.us/j/123", false),
            ev("later", now + 600, &["Marcus Webb"], "", false),
            ev("earlier", now - 900, &["Marcus Webb"], "", false),
            ev("holiday", now, &["Team"], "", true),
        ];
        let mut offered = HashSet::new();
        let got = to_offer(&events, now, &offered);
        let ids: Vec<_> = got.iter().map(|m| m.id.as_str()).collect();
        assert_eq!(ids, vec!["harbor", "zoom-only"]);
        assert_eq!(got[0].attendees, vec!["Dana Kline".to_string()]);
        offered.insert("harbor".to_string());
        let again = to_offer(&events, now + 20, &offered);
        assert_eq!(again.iter().map(|m| m.id.as_str()).collect::<Vec<_>>(), vec!["zoom-only"]);
    }
}
