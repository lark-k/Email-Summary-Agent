import { Alert, Button, Form, Input, Skeleton } from 'antd';
import { ArrowRight, Mail } from 'lucide-react';
import { useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { Navigate, useSearchParams } from 'react-router';

import { useAuthConfig, useHealth, useMe, useSignIn } from '@/api/session';
import { describeError } from '@/app/errorMessage';
import { nextPath } from '@/app/redirect';
import { BrandMark } from '@/components/layout/Brand';
import { LanguageSwitch } from '@/components/layout/LanguageSwitch';

import styles from './LoginPage.module.css';
import { LoginShowcase } from './LoginShowcase';

interface LoginValues {
  email: string;
}

export function LoginPage() {
  const { t } = useTranslation();
  const [search] = useSearchParams();
  const { data: me } = useMe();
  const { data: config, isPending: configPending } = useAuthConfig();
  const { data: health } = useHealth();
  const title = `${t('login.title')} · ${t('app.name')}`;

  useEffect(() => {
    document.title = title;
  }, [title]);

  // Signing in stores the profile, which lands here and moves on.
  if (me) return <Navigate to={nextPath(search)} replace />;

  const mode = config?.mode ?? 'dev';

  return (
    <div className={styles.page}>
      <LoginShowcase />
      <main className={styles.panel}>
        <div className={styles.toolbar}>
          <span className={styles.mobileBrand}>
            <BrandMark size={28} />
            {t('app.name')}
          </span>
          <LanguageSwitch />
        </div>

        <div className={styles.formWrap}>
          <div className={styles.card}>
            <span className={styles.mark} aria-hidden="true">
              <BrandMark size={40} />
            </span>
            <h1 className={styles.title}>{t('login.title')}</h1>
            <p className={styles.subtitle}>{t(`login.${mode}.subtitle`)}</p>

            {configPending ? (
              <Skeleton active paragraph={{ rows: 2 }} title={false} />
            ) : mode === 'dev' ? (
              <DevSignIn />
            ) : (
              <Alert
                className={styles.alert}
                type="info"
                showIcon
                title={t('login.google.unavailable')}
              />
            )}
          </div>
        </div>

        <footer className={styles.footer}>
          <span className={styles.env}>
            <span className={styles.envDot} data-mode={mode} aria-hidden="true" />
            {t(`environment.${mode}`)}
          </span>
          {health?.version && (
            <span className="tabular">{t('environment.version', { version: health.version })}</span>
          )}
        </footer>
      </main>
    </div>
  );
}

function DevSignIn() {
  const { t } = useTranslation();
  const signIn = useSignIn();

  const submit = ({ email }: LoginValues) => signIn.mutate(email);

  return (
    <>
      {signIn.error && (
        <Alert
          className={styles.alert}
          type="error"
          showIcon
          title={describeError(signIn.error, t)}
        />
      )}
      <Form<LoginValues>
        layout="vertical"
        requiredMark={false}
        onFinish={submit}
        onValuesChange={() => signIn.error && signIn.reset()}
        disabled={signIn.isPending}
      >
        <Form.Item
          name="email"
          label={t('login.dev.email')}
          normalize={(value: string) => value.trim()}
          rules={[
            { required: true, message: t('login.dev.emailRequired') },
            { type: 'email', message: t('errors.details.invalid_email') },
          ]}
        >
          <Input
            size="large"
            autoFocus
            autoComplete="email"
            inputMode="email"
            placeholder={t('login.dev.placeholder')}
            prefix={<Mail size={16} className={styles.inputIcon} aria-hidden="true" />}
          />
        </Form.Item>
        <Button
          type="primary"
          htmlType="submit"
          size="large"
          block
          loading={signIn.isPending}
          className={styles.submit}
        >
          {t('login.dev.submit')}
          <ArrowRight size={16} className={styles.submitArrow} aria-hidden="true" />
        </Button>
      </Form>
      <p className={styles.hint}>
        {t('login.dev.hint')} <code>{t('login.dev.command')}</code>
      </p>
    </>
  );
}
