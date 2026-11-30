use super::{configuration_guard::ConfigurationGuard, ConfigStorage, PresetsStorage};
use crate::models::{GlobalPresets, ModelApiFormat, ModelPreset, Project};
use serde::{Deserialize, Serialize};
use std::collections::HashSet;

#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum PresetKind {
    Proxy,
    Model,
}

#[derive(Serialize, Deserialize, PartialEq, Debug)]
pub struct ProjectChoice {
    id: String,
    name: String,
    directory: String,
    cli: String,
    current_name: String,
    current_id: Option<String>,
}

enum Target<'a> {
    Proxy,
    Model(&'a ModelPreset),
}

fn target<'a>(
    presets: &'a GlobalPresets,
    kind: PresetKind,
    id: &str,
) -> Result<Target<'a>, String> {
    match kind {
        PresetKind::Proxy if presets.proxies.iter().any(|proxy| proxy.id == id) => {
            Ok(Target::Proxy)
        }
        PresetKind::Model => presets
            .models
            .iter()
            .find(|model| model.id == id)
            .map(Target::Model)
            .ok_or_else(|| "模型配置已被删除，请重新打开配置列表。".into()),
        _ => Err("代理配置已被删除，请重新打开配置列表。".into()),
    }
}

impl Target<'_> {
    fn choice(&self, project: &Project, presets: &GlobalPresets) -> Option<ProjectChoice> {
        let cfg = &project.config;
        let (cli, current_id, label) = match self {
            Self::Proxy => {
                let (specific, legacy) = match cfg.mode.as_str() {
                    "claude" => (&cfg.claude_proxy_preset_id, &cfg.proxy),
                    "codex" => (&cfg.codex_proxy_preset_id, &cfg.codex_api_key),
                    _ => return None,
                };
                let id = specific.as_ref().or(cfg.proxy_preset_id.as_ref());
                let name = presets
                    .proxies
                    .iter()
                    .find(|p| Some(&p.id) == id)
                    .map(|p| p.name.as_str())
                    .unwrap_or(if legacy.trim().is_empty() {
                        "无代理"
                    } else {
                        "手动代理"
                    });
                (&cfg.mode, id, name)
            }
            Self::Model(model) => {
                if cfg.mode != "custom" {
                    return None;
                }
                let (format, specific) = match cfg.custom_cli.as_str() {
                    "claude" => (
                        ModelApiFormat::AnthropicMessages,
                        &cfg.claude_model_preset_id,
                    ),
                    "codex" if !model.model.trim().is_empty() => {
                        (ModelApiFormat::OpenaiResponses, &cfg.codex_model_preset_id)
                    }
                    _ => return None,
                };
                let endpoint = model.endpoint(format).trim();
                if !(endpoint.starts_with("https://") || endpoint.starts_with("http://")) {
                    return None;
                }
                let id = specific.as_ref().or(cfg.model_preset_id.as_ref());
                let legacy = if !cfg.model.trim().is_empty() {
                    &cfg.model
                } else if !cfg.base_url.trim().is_empty() {
                    "手动配置"
                } else {
                    "未设置模型"
                };
                let name = presets
                    .models
                    .iter()
                    .find(|p| Some(&p.id) == id)
                    .map(|p| p.name.as_str())
                    .unwrap_or(legacy);
                (&cfg.custom_cli, id, name)
            }
        };
        Some(ProjectChoice {
            id: project.id.clone(),
            name: project.name.clone(),
            directory: project.working_directory.clone(),
            cli: cli.clone(),
            current_name: label.into(),
            current_id: current_id.cloned(),
        })
    }
}

#[tauri::command]
pub fn preview_preset_projects(
    kind: PresetKind,
    preset_id: String,
) -> Result<Vec<ProjectChoice>, String> {
    let _guard = ConfigurationGuard::acquire()?;
    let projects = ConfigStorage::get_projects()?;
    let presets = PresetsStorage::load();
    let target = target(&presets, kind, &preset_id)?;
    Ok(projects
        .iter()
        .filter_map(|p| target.choice(p, &presets))
        .collect())
}

fn apply_selection(
    projects: &mut [Project],
    presets: &GlobalPresets,
    kind: PresetKind,
    preset_id: &str,
    selected: &[ProjectChoice],
) -> Result<usize, String> {
    let target = target(presets, kind, preset_id)?;
    if selected.is_empty() {
        return Err("请选择项目。".into());
    }
    let mut ids = HashSet::new();
    for choice in selected {
        let current = projects
            .iter()
            .find(|project| project.id == choice.id)
            .and_then(|project| target.choice(project, presets));
        if current.as_ref() != Some(choice) || !ids.insert(choice.id.as_str()) {
            return Err("项目或配置已经变化，请刷新列表后重新确认。".into());
        }
    }
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    let mut changed = 0;
    for p in projects.iter_mut().filter(|p| ids.contains(p.id.as_str())) {
        let c = &mut p.config;
        let (slot, fallback) = match kind {
            PresetKind::Proxy if c.mode == "codex" => {
                (&mut c.codex_proxy_preset_id, &c.proxy_preset_id)
            }
            PresetKind::Proxy => (&mut c.claude_proxy_preset_id, &c.proxy_preset_id),
            PresetKind::Model if c.custom_cli == "codex" => {
                (&mut c.codex_model_preset_id, &c.model_preset_id)
            }
            PresetKind::Model => (&mut c.claude_model_preset_id, &c.model_preset_id),
        };
        if slot.as_deref().or(fallback.as_deref()) != Some(preset_id) {
            *slot = Some(preset_id.to_owned());
            p.updated_at = now;
            changed += 1;
        }
    }
    Ok(changed)
}

#[tauri::command]
pub fn apply_preset_projects(
    kind: PresetKind,
    preset_id: String,
    selected: Vec<ProjectChoice>,
) -> Result<usize, String> {
    let _guard = ConfigurationGuard::acquire()?;
    let mut config = ConfigStorage::load_config_v2()?;
    let changed = apply_selection(
        &mut config.projects,
        &PresetsStorage::load(),
        kind,
        &preset_id,
        &selected,
    )?;
    if changed > 0 {
        ConfigStorage::save_config_v2(&config)?;
    }
    Ok(changed)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::{ProjectConfig, ProxyPreset};

    fn project(id: &str, mode: &str, cli: &str) -> Project {
        let mut p = Project::new(
            id.into(),
            format!("/projects/{id}"),
            ProjectConfig {
                mode: mode.into(),
                custom_cli: cli.into(),
                ..ProjectConfig::default()
            },
            false,
        );
        p.id = id.into();
        p
    }

    fn presets() -> GlobalPresets {
        GlobalPresets {
            proxies: vec![ProxyPreset {
                id: "p".into(),
                name: "工作代理".into(),
                url: "http://localhost:8080".into(),
                python_connection: None,
            }],
            models: vec![ModelPreset {
                id: "m".into(),
                name: "工作模型".into(),
                model: "model".into(),
                claude_base_url: String::new(),
                codex_base_url: String::new(),
                base_url: "https://example.test/v1".into(),
                api_format: Some(ModelApiFormat::OpenaiResponses),
                token: "fixture".into(),
            }],
            ..GlobalPresets::default()
        }
    }

    #[test]
    fn model_only_targets_matching_custom_cli_including_legacy_endpoints() {
        let mut db = presets();
        let mut projects = [
            project("a", "custom", "codex"),
            project("b", "custom", "claude"),
            project("c", "codex", "codex"),
            project("d", "claude", "claude"),
        ];
        projects[0].config.claude_model_preset_id = Some("old-claude".into());
        let choice = target(&db, PresetKind::Model, "m").unwrap();
        let selected: Vec<_> = projects
            .iter()
            .filter_map(|p| choice.choice(p, &db))
            .collect();
        assert_eq!(selected.len(), 1);
        assert_eq!(selected[0].id, "a");
        assert_eq!(
            apply_selection(&mut projects, &db, PresetKind::Model, "m", &selected).unwrap(),
            1
        );
        assert_eq!(
            projects[0].config.codex_model_preset_id.as_deref(),
            Some("m")
        );
        assert_eq!(
            projects[0].config.claude_model_preset_id.as_deref(),
            Some("old-claude")
        );
        db.models[0].claude_base_url = "https://example.test/claude".into();
        let choice = target(&db, PresetKind::Model, "m").unwrap();
        assert_eq!(
            projects
                .iter()
                .filter_map(|p| choice.choice(p, &db))
                .count(),
            2
        );
    }

    #[test]
    fn proxy_subset_validated_before_any_write_and_repeat_is_noop() {
        let db = presets();
        let mut projects = [
            project("a", "claude", "claude"),
            project("b", "codex", "codex"),
            project("c", "custom", "codex"),
        ];
        let choice = target(&db, PresetKind::Proxy, "p").unwrap();
        let selected: Vec<_> = projects
            .iter()
            .filter_map(|p| choice.choice(p, &db))
            .collect();
        assert_eq!(selected.len(), 2);
        projects[1].config.mode = "custom".into();
        assert!(apply_selection(&mut projects, &db, PresetKind::Proxy, "p", &selected).is_err());
        assert!(projects[0].config.claude_proxy_preset_id.is_none());
        assert_eq!(
            apply_selection(&mut projects, &db, PresetKind::Proxy, "p", &selected[..1]).unwrap(),
            1
        );
        assert!(projects[0].config.codex_proxy_preset_id.is_none());
        assert!(projects[1].config.codex_proxy_preset_id.is_none());
        let reselected = [choice.choice(&projects[0], &db).unwrap()];
        assert_eq!(
            apply_selection(&mut projects, &db, PresetKind::Proxy, "p", &reselected).unwrap(),
            0
        );
    }
}
