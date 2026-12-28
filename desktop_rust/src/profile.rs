//! Profile changes that affect the live panel are committed before playback
//! or Windows mixer state is changed.
use crate::model::{Config, Panel, Preset, Settings, Store};
use std::{
    fs,
    io::ErrorKind,
    time::{Duration, Instant},
};

#[derive(Clone, Default)]
enum Draft {
    // The user has not answered the recovery prompt yet.
    Pending(Box<Panel>),
    // Keep an unassigned draft on disk while using a saved preset.
    Parked,
    #[default]
    Live,
}

pub struct Profile {
    pub store: Store,
    pub config: Config,
    pub settings: Settings,
    settings_pending: bool,
    draft: Draft,
    save_at: Option<Instant>,
}

fn note<T: Default>(errors: &mut Vec<String>, r: Result<T, String>) -> T {
    r.unwrap_or_else(|e| {
        errors.push(e);
        T::default()
    })
}

impl Profile {
    pub fn open(store: Store, errors: &mut Vec<String>) -> Self {
        let config = note(
            errors,
            store
                .read("configuration.json")
                .and_then(|v| v.map(Config::parse).transpose()),
        )
        .unwrap_or_default();
        let draft = note(
            errors,
            store.read("draft.json").and_then(|v| {
                v.map(|d| {
                    let panel: Panel = serde_json::from_value(d).map_err(|e| e.to_string())?;
                    panel.validate()?;
                    Ok::<_, String>(panel)
                })
                .transpose()
            }),
        );
        let settings = store.settings();
        let settings_pending = settings.is_err() || !store.root.join("preferences.json").exists();
        let settings = note(errors, settings);
        if !errors.is_empty() {
            if let Err(e) = store.backup() {
                errors.push(e);
            }
        }

        if let Err(e) = store.import_sounds(&config, draft.as_ref()) {
            errors.push(e);
        }
        Self {
            store,
            config,
            settings,
            settings_pending,
            draft: draft.map_or(Draft::Live, |p| Draft::Pending(Box::new(p))),
            save_at: None,
        }
    }

    pub fn dirty(&self) -> bool {
        self.config.active != self.config.baseline
    }

    pub fn has_draft(&self) -> bool {
        matches!(self.draft, Draft::Pending(_))
    }

    pub fn schedule(&mut self) {
        if !self.has_draft() {
            self.save_at = Some(Instant::now() + Duration::from_millis(300));
        }
    }

    pub fn autosave(&mut self, now: Instant) -> Result<(), String> {
        if self.save_at.is_some_and(|t| now >= t) {
            self.save_at = None;
            self.persist()?;
        }
        Ok(())
    }

    pub fn save_settings(&mut self) -> Result<(), String> {
        self.settings_pending = true;
        self.store.write("preferences.json", &self.settings)?;
        self.settings_pending = false;
        Ok(())
    }

    fn commit(&mut self, next: Config, mut draft: Draft) -> Result<(), String> {
        let dirty = next.active != next.baseline;
        // A pending draft may still live only in the legacy directory.
        match &draft {
            Draft::Pending(panel) => self.store.write("draft.json", panel)?,
            _ if dirty => {
                self.store.write("draft.json", &next.active)?;
                draft = Draft::Live;
            }
            _ => {}
        }
        if self.settings_pending {
            self.save_settings()?;
        }
        let mut committed = next.clone();
        committed.active = committed.baseline.clone();
        self.store.write("configuration.json", &committed)?;
        if !dirty && matches!(draft, Draft::Live) {
            if let Err(e) = fs::remove_file(self.store.root.join("draft.json")) {
                if e.kind() != ErrorKind::NotFound {
                    return Err(format!("Не удалось удалить черновик: {e}"));
                }
            }
        }
        self.config = next;
        self.draft = draft;
        self.save_at = None;
        Ok(())
    }

    pub fn persist(&mut self) -> Result<(), String> {
        self.commit(self.config.clone(), self.draft.clone())
    }

    pub fn discard(&mut self) -> Result<(), String> {
        let mut next = self.config.clone();
        next.active = next.baseline.clone();
        let draft = if matches!(self.draft, Draft::Parked) {
            Draft::Parked
        } else {
            Draft::Live
        };
        self.commit(next, draft)
    }

    pub fn resolve_draft(&mut self, restore: bool) -> Result<bool, String> {
        let Draft::Pending(panel) = &self.draft else {
            return Ok(false);
        };
        let mut next = self.config.clone();
        if restore {
            next.active = (**panel).clone();
        }
        self.commit(next, Draft::Live)?;
        Ok(restore)
    }

    pub fn save(&mut self, slot: usize, name: String) -> Result<(), String> {
        let mut next = self.config.clone();
        next.save(slot, name);
        self.commit(next, Draft::Live)
    }

    pub fn edit(&mut self, slot: usize, name: String, panel: Panel) -> Result<bool, String> {
        panel.validate()?;
        let mut next = self.config.clone();
        let active = next.active_preset_slot == Some(slot + 1);
        let changed = active && panel != next.active;
        if active {
            next.active = panel;
            next.save(slot, name);
        } else {
            next.presets[slot] = Some(Preset { name, panel });
        }
        self.commit(next, self.draft.clone())?;
        Ok(changed)
    }

    pub fn load(&mut self, slot: usize) -> Result<bool, String> {
        let mut next = self.config.clone();
        if !next.load(slot) {
            return Ok(false);
        }
        let switched = self.config.active_preset_slot != next.active_preset_slot;
        let draft = if self.config.active_preset_slot.is_none() && self.dirty() && !self.has_draft()
        {
            self.store.write("draft.json", &self.config.active)?;
            Draft::Parked
        } else {
            self.draft.clone()
        };
        self.commit(next, draft)?;
        // Selecting the same slot saves it without interrupting playback.
        Ok(switched)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct TestDir(std::path::PathBuf);
    impl TestDir {
        fn new() -> Self {
            Self(std::env::temp_dir().join(uuid::Uuid::new_v4().to_string()))
        }
        fn open(&self) -> Profile {
            let mut errors = Vec::new();
            let profile = Profile::open(
                Store {
                    root: self.0.join("rust"),
                    legacy: self.0.join("legacy"),
                },
                &mut errors,
            );
            assert!(errors.is_empty(), "{errors:?}");
            profile
        }
    }
    impl Drop for TestDir {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn failed_write_keeps_previous_preset_and_unsaved_changes() {
        let dir = TestDir::new();
        let mut p = dir.open();
        p.save(0, "A".into()).unwrap();
        p.save(1, "B".into()).unwrap();
        p.config.active.channels[0].muted = true;
        // A directory in place of the temporary file fails even as administrator.
        fs::create_dir(p.store.root.join("configuration.json.tmp")).unwrap();
        assert!(p.load(0).is_err());
        assert!(p.save(3, "C".into()).is_err());
        assert_eq!(p.config.active_preset_slot, Some(2));
        assert!(p.config.presets[3].is_none());
        assert!(p.config.active.channels[0].muted && p.dirty());
        assert_eq!(dir.open().config.active_preset_slot, Some(2));
    }

    #[test]
    fn reselect_saves_without_restarting_and_active_edits_survive_switch() {
        let dir = TestDir::new();
        let mut p = dir.open();
        p.save(0, "A".into()).unwrap();
        p.save(1, "B".into()).unwrap();
        p.config.active.channels[1] = crate::model::Channel::new("microphone");
        assert!(!p.load(1).unwrap());
        assert!(!p.dirty());
        let mut p = dir.open();
        assert_eq!(p.config.active.channels[1].channel_kind, "microphone");
        let mut panel = p.config.active.clone();
        panel.channels[0].muted = true;
        assert!(p.edit(1, "B2".into(), panel.clone()).unwrap());
        assert!(!p.edit(1, "B3".into(), panel.clone()).unwrap());
        assert!(p.load(0).unwrap());
        assert!(!p.config.active.channels[0].muted);
        assert!(p.load(1).unwrap());
        assert_eq!(p.config.active, panel);
        assert_eq!(p.config.presets[1].as_ref().unwrap().name, "B3");
    }

    #[test]
    fn parked_draft_survives_restart_and_can_be_recovered_or_discarded() {
        let dir = TestDir::new();
        let mut p = dir.open();
        assert!(!p.edit(2, "C".into(), Panel::default()).unwrap());
        p.config.active.channels[0].muted = true;
        p.schedule();
        p.autosave(Instant::now() + Duration::from_secs(1)).unwrap();
        assert!(p.load(2).unwrap());
        p.persist().unwrap();
        let mut p = dir.open();
        assert!(p.has_draft());
        assert!(p.resolve_draft(true).unwrap());
        assert!(p.config.active.channels[0].muted);
        assert!(p.dirty());
        p.discard().unwrap();
        let p = dir.open();
        assert!(!p.has_draft());
        assert_eq!(p.config.active, Panel::default());
    }
}
