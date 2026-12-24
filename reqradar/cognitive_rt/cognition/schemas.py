from __future__ import annotations

"""Agent 层 - LLM function calling schemas"""

PROJECT_PROFILE_SCHEMA = {
    "name": "build_project_profile",
    "description": "根据代码结构和技术栈信息，构建项目画像",
    "parameters": {
        "type": "object",
        "properties": {
            "description": {
                "type": "string",
                "description": "项目的一句话描述（50字以内）",
            },
            "architecture_style": {
                "type": "string",
                "description": "架构风格（如：分层架构、微服务、单体应用等）",
            },
            "tech_stack": {
                "type": "object",
                "properties": {
                    "languages": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "使用的编程语言",
                    },
                    "frameworks": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "使用的框架",
                    },
                    "key_dependencies": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "关键依赖库",
                    },
                },
                "description": "技术栈信息",
            },
            "modules": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "模块名称"},
                        "responsibility": {"type": "string", "description": "模块职责描述"},
                        "key_classes": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "核心类名列表",
                        },
                        "dependencies": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "依赖的其他模块",
                        },
                    },
                    "required": ["name", "responsibility"],
                },
                "description": "项目模块列表（按目录划分，最多10个）",
            },
        },
        "required": ["description", "architecture_style", "modules"],
    },
}

GENERATE_BATCH_MODULE_SUMMARIES_SCHEMA = {
    "name": "generate_batch_module_summaries",
    "description": "批量生成多个模块的代码摘要",
    "parameters": {
        "type": "object",
        "properties": {
            "summaries": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "module_name": {"type": "string", "description": "模块名称"},
                        "summary": {"type": "string", "description": "模块功能摘要（100-200字）"},
                    },
                    "required": ["module_name", "summary"],
                },
                "description": "所有模块的摘要列表",
            },
        },
        "required": ["summaries"],
    },
}

STEP_OUTPUT_SCHEMA = {
    "name": "step_assessment",
    "description": "每步分析评估：维度状态、新发现、后续行动、是否终止",
    "parameters": {
        "type": "object",
        "properties": {
            "reasoning": {
                "type": "string",
                "description": "本轮CoT推理摘要：当前阶段判断、缺口分析、行动理由（100字以内）",
            },
            "dimension_status": {
                "type": "object",
                "description": "各维度当前评估",
                "properties": {
                    "understanding": {
                        "type": "string",
                        "enum": ["insufficient", "in_progress", "sufficient"],
                    },
                    "impact": {
                        "type": "string",
                        "enum": ["insufficient", "in_progress", "sufficient"],
                    },
                    "risk": {
                        "type": "string",
                        "enum": ["insufficient", "in_progress", "sufficient"],
                    },
                    "change": {
                        "type": "string",
                        "enum": ["insufficient", "in_progress", "sufficient"],
                    },
                    "decision": {
                        "type": "string",
                        "enum": ["insufficient", "in_progress", "sufficient"],
                    },
                    "evidence": {
                        "type": "string",
                        "enum": ["insufficient", "in_progress", "sufficient"],
                    },
                    "verification": {
                        "type": "string",
                        "enum": ["insufficient", "in_progress", "sufficient"],
                    },
                },
                "required": [
                    "understanding",
                    "impact",
                    "risk",
                    "change",
                    "decision",
                    "evidence",
                    "verification",
                ],
            },
            "key_findings": {
                "type": "array",
                "description": "本轮新发现（0-5条）",
                "items": {
                    "type": "object",
                    "properties": {
                        "dimension": {"type": "string", "description": "所属维度"},
                        "finding": {"type": "string", "description": "具体发现，引用证据来源"},
                        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
                    },
                    "required": ["dimension", "finding", "confidence"],
                },
            },
            "next_actions": {
                "type": "array",
                "description": "建议的后续行动（0-3条）",
                "items": {
                    "type": "object",
                    "properties": {
                        "priority": {"type": "integer", "description": "1=最高"},
                        "action": {"type": "string", "description": "建议的下一步"},
                        "reason": {"type": "string"},
                        "suggested_tools": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "推荐工具",
                        },
                    },
                    "required": ["priority", "action", "reason"],
                },
            },
            "final_step": {
                "type": "boolean",
                "description": "所有维度已达sufficient，无需继续分析",
            },
        },
        "required": ["reasoning", "dimension_status"],
    },
}

MEMORY_EVOLUTION_SCHEMA = {
    "name": "evolve_memory",
    "description": "记忆进化：比对分析发现与已有记忆，产出更新操作",
    "parameters": {
        "type": "object",
        "properties": {
            "comparisons": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "category": {
                            "type": "string",
                            "enum": ["term", "module", "constraint", "tech_stack", "overview"],
                        },
                        "candidate_key": {"type": "string"},
                        "existing_match": {"type": "string"},
                        "action": {"type": "string", "enum": ["add", "update", "skip", "merge"]},
                        "reason": {"type": "string"},
                    },
                    "required": ["category", "candidate_key", "action"],
                },
            },
            "operations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "target": {
                            "type": "string",
                            "enum": ["terms", "modules", "constraints", "tech_stack", "overview"],
                        },
                        "action": {"type": "string", "enum": ["add", "update", "skip"]},
                        "data": {"type": "object"},
                    },
                    "required": ["target", "action", "data"],
                },
            },
            "changelog_entry": {
                "type": "string",
                "description": "本次记忆变更摘要（50字以内）",
            },
        },
        "required": ["operations", "changelog_entry"],
    },
}

REPORT_DATA_SCHEMA = {
    "type": "object",
    "properties": {
        "requirement_title": {"type": "string"},
        "requirement_path": {"type": "string"},
        "timestamp": {"type": "string"},
        "impact_scope": {"type": "string"},
        "requirement_understanding": {"type": "string"},
        "executive_summary": {"type": "string"},
        "technical_summary": {"type": "string"},
        "impact_narrative": {"type": "string"},
        "risk_narrative": {"type": "string"},
        "risk_level": {"type": "string", "enum": ["critical", "high", "medium", "low", "unknown"]},
        "decision_highlights": {"type": "array", "items": {"type": "string"}},
        "impact_domains": {"type": "array"},
        "impact_modules": {"type": "array"},
        "change_assessment": {"type": "array"},
        "risks": {"type": "array"},
        "decision_summary": {"type": "object"},
        "evidence_items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string"},
                    "source": {"type": "string"},
                    "summary": {"type": "string"},
                    "confidence": {"type": "string"},
                },
                "required": ["kind", "source", "summary"],
            },
        },
        "verification_points": {"type": "array", "items": {"type": "string"}},
        "implementation_suggestion": {"type": "string"},
        "priority": {"type": "string"},
        "priority_reason": {"type": "string"},
        "terms": {"type": "array"},
        "keywords": {"type": "array", "items": {"type": "string"}},
        "constraints": {"type": "array", "items": {"type": "string"}},
        "structured_constraints": {"type": "array"},
        "contributors": {"type": "array"},
        "warnings": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["requirement_title", "risk_level"],
}
