-- 魔云腾大规模云手机控制平台 - 数据库扩展
-- Phase 1: 基础架构搭建

-- 1. 任务进度表（用于批量任务进度追踪）
CREATE TABLE IF NOT EXISTS task_progress (
    id SERIAL PRIMARY KEY,
    task_id INTEGER NOT NULL,
    device_id INTEGER REFERENCES devices(id) ON DELETE CASCADE,
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',  -- pending/running/success/failed
    progress INTEGER DEFAULT 0,  -- 0-100
    message TEXT,
    error_detail TEXT,
    started_at TIMESTAMP WITH TIME ZONE,
    completed_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- 2. 批量任务表（扩展现有tasks表的批量功能）
CREATE TABLE IF NOT EXISTS batch_tasks (
    id SERIAL PRIMARY KEY,
    batch_id VARCHAR(100) UNIQUE NOT NULL,
    task_type VARCHAR(50) NOT NULL,  -- register/set_avatar/set_nickname/nurturing
    total_count INTEGER NOT NULL DEFAULT 0,
    success_count INTEGER DEFAULT 0,
    failed_count INTEGER DEFAULT 0,
    running_count INTEGER DEFAULT 0,
    progress_percentage DECIMAL(5,2) DEFAULT 0,
    status VARCHAR(20) DEFAULT 'pending',  -- pending/running/completed/failed/cancelled
    config JSONB,  -- 任务配置参数
    result JSONB,  -- 任务结果统计
    created_by VARCHAR(100),
    started_at TIMESTAMP WITH TIME ZONE,
    completed_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- 3. 坐标配置表（用于不同分辨率的UI自动化坐标）
CREATE TABLE IF NOT EXISTS coordinate_configs (
    id SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    resolution VARCHAR(20) NOT NULL,  -- 720x1280, 1080x1920等
    app_name VARCHAR(50) NOT NULL DEFAULT 'xiaohongshu',
    action_type VARCHAR(50) NOT NULL,  -- login/set_avatar/set_nickname等
    coordinates JSONB NOT NULL,  -- 坐标数据
    description TEXT,
    is_active BOOLEAN DEFAULT true,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    UNIQUE(resolution, app_name, action_type)
);

-- 4. 头像库表（用于批量设置头像）
CREATE TABLE IF NOT EXISTS avatar_library (
    id SERIAL PRIMARY KEY,
    file_name VARCHAR(255) NOT NULL,
    file_path VARCHAR(500) NOT NULL,
    file_size INTEGER,
    category VARCHAR(50) DEFAULT 'default',  -- male/female/cartoon/default等
    tags VARCHAR(255)[],
    is_used BOOLEAN DEFAULT false,
    used_count INTEGER DEFAULT 0,
    uploaded_by VARCHAR(100),
    uploaded_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- 5. 投屏会话表（用于管理设备投屏状态）
CREATE TABLE IF NOT EXISTS streaming_sessions (
    id SERIAL PRIMARY KEY,
    device_id INTEGER REFERENCES devices(id) ON DELETE CASCADE,
    session_id VARCHAR(100) UNIQUE NOT NULL,
    stream_type VARCHAR(20) NOT NULL,  -- webrtc/rtmp/screenshot
    stream_url TEXT,
    quality VARCHAR(20) DEFAULT 'medium',  -- high/medium/low
    status VARCHAR(20) DEFAULT 'active',  -- active/stopped/error
    viewer_count INTEGER DEFAULT 0,
    bandwidth_usage BIGINT DEFAULT 0,  -- bytes
    started_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    stopped_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- 6. 扩展devices表
ALTER TABLE devices ADD COLUMN IF NOT EXISTS tags VARCHAR(255)[];
ALTER TABLE devices ADD COLUMN IF NOT EXISTS health_score INTEGER DEFAULT 100;
ALTER TABLE devices ADD COLUMN IF NOT EXISTS total_tasks INTEGER DEFAULT 0;
ALTER TABLE devices ADD COLUMN IF NOT EXISTS success_tasks INTEGER DEFAULT 0;
ALTER TABLE devices ADD COLUMN IF NOT EXISTS failed_tasks INTEGER DEFAULT 0;
ALTER TABLE devices ADD COLUMN IF NOT EXISTS last_task_at TIMESTAMP WITH TIME ZONE;

-- 7. 扩展accounts表
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS avatar_url VARCHAR(500);
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS avatar_set_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS nickname_set_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS xhs_id VARCHAR(100);
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS tags VARCHAR(255)[];
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS register_ip VARCHAR(50);
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS register_device_info JSONB;

-- 8. 创建索引优化查询性能
CREATE INDEX IF NOT EXISTS idx_task_progress_task_id ON task_progress(task_id);
CREATE INDEX IF NOT EXISTS idx_task_progress_device_id ON task_progress(device_id);
CREATE INDEX IF NOT EXISTS idx_task_progress_status ON task_progress(status);
CREATE INDEX IF NOT EXISTS idx_task_progress_created_at ON task_progress(created_at DESC);

CREATE INDEX IF NOT EXISTS idx_batch_tasks_batch_id ON batch_tasks(batch_id);
CREATE INDEX IF NOT EXISTS idx_batch_tasks_status ON batch_tasks(status);
CREATE INDEX IF NOT EXISTS idx_batch_tasks_task_type ON batch_tasks(task_type);
CREATE INDEX IF NOT EXISTS idx_batch_tasks_created_at ON batch_tasks(created_at DESC);

CREATE INDEX IF NOT EXISTS idx_coordinate_configs_resolution ON coordinate_configs(resolution);
CREATE INDEX IF NOT EXISTS idx_coordinate_configs_app_action ON coordinate_configs(app_name, action_type);

CREATE INDEX IF NOT EXISTS idx_avatar_library_category ON avatar_library(category);
CREATE INDEX IF NOT EXISTS idx_avatar_library_is_used ON avatar_library(is_used);

CREATE INDEX IF NOT EXISTS idx_streaming_sessions_device_id ON streaming_sessions(device_id);
CREATE INDEX IF NOT EXISTS idx_streaming_sessions_status ON streaming_sessions(status);
CREATE INDEX IF NOT EXISTS idx_streaming_sessions_session_id ON streaming_sessions(session_id);

CREATE INDEX IF NOT EXISTS idx_devices_tags ON devices USING GIN(tags);
CREATE INDEX IF NOT EXISTS idx_devices_health_score ON devices(health_score);
CREATE INDEX IF NOT EXISTS idx_devices_status ON devices(status);

CREATE INDEX IF NOT EXISTS idx_accounts_tags ON accounts USING GIN(tags);
CREATE INDEX IF NOT EXISTS idx_accounts_xhs_id ON accounts(xhs_id);
CREATE INDEX IF NOT EXISTS idx_accounts_status ON accounts(status);

-- 9. 插入默认坐标配置（小红书1080x1920分辨率）
INSERT INTO coordinate_configs (name, resolution, app_name, action_type, coordinates, description) VALUES
('小红书注册-1080x1920', '1080x1920', 'xiaohongshu', 'register',
 '{"agree_button": [540, 1700], "phone_input": [540, 800], "code_button": [900, 800], "code_input": [540, 900], "country_selector": [200, 800]}',
 '小红书注册流程坐标配置'),
('小红书设置头像-1080x1920', '1080x1920', 'xiaohongshu', 'set_avatar',
 '{"me_tab": [972, 1824], "avatar_click": [540, 384], "album_select": [540, 1536], "image_select": [216, 576], "confirm_button": [972, 192]}',
 '小红书设置头像流程坐标配置'),
('小红书设置昵称-1080x1920', '1080x1920', 'xiaohongshu', 'set_nickname',
 '{"me_tab": [972, 1824], "profile_edit": [972, 384], "nickname_input": [540, 576], "save_button": [972, 192]}',
 '小红书设置昵称流程坐标配置')
ON CONFLICT (resolution, app_name, action_type) DO NOTHING;

-- 10. 创建更新时间触发器函数
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ language 'plpgsql';

-- 11. 为需要的表添加更新时间触发器
CREATE TRIGGER update_task_progress_updated_at BEFORE UPDATE ON task_progress
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

CREATE TRIGGER update_batch_tasks_updated_at BEFORE UPDATE ON batch_tasks
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

CREATE TRIGGER update_coordinate_configs_updated_at BEFORE UPDATE ON coordinate_configs
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();
