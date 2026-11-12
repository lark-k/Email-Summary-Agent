import { Avatar, Dropdown, Skeleton, Tag } from 'antd';
import type { MenuProps } from 'antd';
import { ChevronDown, LogOut, UserRound } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { useMe, useSignOut } from '@/api/session';
import type { UserProfile } from '@/api/session';

import styles from './UserMenu.module.css';

function initials(user: UserProfile): string {
  const source = user.name?.trim() || user.email.split('@')[0] || '?';
  const parts = source.split(/[\s._-]+/).filter(Boolean);
  const letters = parts.length > 1 ? `${parts[0]![0]}${parts[1]![0]}` : source.slice(0, 2);
  return letters.toUpperCase();
}

export function UserMenu() {
  const { t } = useTranslation();
  const { data: user, isPending } = useMe();
  const signOut = useSignOut();

  if (isPending) {
    return <Skeleton.Avatar active size={32} />;
  }

  if (!user) {
    return (
      <div className={styles.trigger} data-guest title={t('user.guestHint')}>
        <Avatar size={32} className={styles.guestAvatar} icon={<UserRound size={16} />} />
        <span className={styles.name}>{t('user.guest')}</span>
      </div>
    );
  }

  const items: MenuProps['items'] = [
    {
      key: 'profile',
      disabled: true,
      className: styles.profileItem,
      label: (
        <div className={styles.profile}>
          <span className={styles.profileHint}>{t('user.signedInAs')}</span>
          <span className={styles.profileEmail}>{user.email}</span>
        </div>
      ),
    },
    { type: 'divider' },
    {
      key: 'sign-out',
      icon: <LogOut size={15} />,
      label: t('user.signOut'),
      onClick: () => signOut.mutate(),
    },
  ];

  return (
    <Dropdown menu={{ items }} trigger={['click']} placement="bottomRight">
      <button type="button" className={styles.trigger}>
        <Avatar size={32} className={styles.avatar}>
          {initials(user)}
        </Avatar>
        <span className={styles.identity}>
          <span className={styles.name}>{user.name || user.email}</span>
          <Tag className={styles.role} data-role={user.role} variant="filled">
            {t(`user.roles.${user.role}`)}
          </Tag>
        </span>
        <ChevronDown size={15} className={styles.chevron} aria-hidden="true" />
      </button>
    </Dropdown>
  );
}
