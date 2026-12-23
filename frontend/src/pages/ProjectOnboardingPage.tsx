import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Input, message } from 'antd';
import { createProject } from '@/api/projects';
import Button from '@/components/ui/Button';
import PageHeader from '@/components/ui/PageHeader';

export default function ProjectOnboardingPage() {
  const navigate = useNavigate();
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [loading, setLoading] = useState(false);

  const submit = async () => {
    if (!name.trim()) {
      message.warning('请输入项目名称');
      return;
    }
    setLoading(true);
    try {
      const project = await createProject({ name: name.trim(), description: description.trim(), source_type: 'empty' });
      navigate(`/projects/${project.id}`);
    } catch {
      message.error('创建项目失败');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div>
      <PageHeader title="新建项目" subtitle="创建项目并开始建立项目认知" />
      <div style={{ maxWidth: 520, display: 'flex', flexDirection: 'column', gap: '12px' }}>
        <label>
          项目名称 *
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="输入项目名称" />
        </label>
        <label>
          项目描述
          <Input.TextArea value={description} onChange={(e) => setDescription(e.target.value)} rows={3} placeholder="业务领域/项目定位" />
        </label>
        <div>
          <Button variant="accent" onClick={submit} disabled={loading}>
            {loading ? '创建中...' : '创建项目'}
          </Button>
        </div>
      </div>
    </div>
  );
}
