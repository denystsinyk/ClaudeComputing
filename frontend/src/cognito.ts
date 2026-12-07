export interface CognitoConfig {
  region: string
  clientId: string
}

export interface CognitoSession {
  accessToken: string
  refreshToken: string
  expiresIn: number
}

export interface NewPasswordChallenge {
  username: string
  session: string
}

interface CognitoResponse {
  ChallengeName?: string
  ChallengeParameters?: Record<string, string>
  Session?: string
  AuthenticationResult?: { AccessToken?: string; RefreshToken?: string; ExpiresIn?: number }
  __type?: string
}

export function configuredCognito(): CognitoConfig | null {
  const region = import.meta.env.VITE_COGNITO_REGION
  const clientId = import.meta.env.VITE_COGNITO_CLIENT_ID
  return region && clientId ? { region, clientId } : null
}

async function request(config: CognitoConfig, action: string, body: object): Promise<CognitoResponse> {
  const response = await fetch(`https://cognito-idp.${config.region}.amazonaws.com/`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/x-amz-json-1.1',
      'X-Amz-Target': `AWSCognitoIdentityProviderService.${action}`,
    },
    body: JSON.stringify({ ClientId: config.clientId, ...body }),
  })
  const payload = await response.json() as CognitoResponse
  if (!response.ok) {
    switch (payload.__type?.split('#').pop()) {
      case 'InvalidPasswordException':
        throw new Error('Use at least 12 characters, including uppercase, lowercase, and a number.')
      case 'NotAuthorizedException':
      case 'UserNotFoundException':
        throw new Error('The credentials or sign-in session are invalid. Check your invitation and try again.')
      case 'TooManyRequestsException':
        throw new Error('Too many sign-in attempts. Try again shortly.')
      default:
        throw new Error('Sign-in could not be completed. Try again or contact the team.')
    }
  }
  return payload
}

function tokens(response: CognitoResponse, existingRefreshToken?: string): CognitoSession {
  const { AccessToken, RefreshToken, ExpiresIn } = response.AuthenticationResult ?? {}
  const refreshToken = RefreshToken ?? existingRefreshToken
  if (!AccessToken || !refreshToken || !ExpiresIn || ExpiresIn <= 0) {
    throw new Error('Sign-in could not be completed. Try again or contact the team.')
  }
  return { accessToken: AccessToken, refreshToken, expiresIn: ExpiresIn }
}

export async function signIn(config: CognitoConfig, email: string, password: string) {
  const response = await request(config, 'InitiateAuth', {
    AuthFlow: 'USER_PASSWORD_AUTH',
    AuthParameters: { USERNAME: email, PASSWORD: password },
  })
  if (response.ChallengeName === 'NEW_PASSWORD_REQUIRED' && response.Session) {
    return {
      challenge: {
        username: response.ChallengeParameters?.USER_ID_FOR_SRP ?? response.ChallengeParameters?.USERNAME ?? email,
        session: response.Session,
      },
    }
  }
  return { tokens: tokens(response) }
}

export async function setFirstPassword(config: CognitoConfig, challenge: NewPasswordChallenge, password: string) {
  const response = await request(config, 'RespondToAuthChallenge', {
    ChallengeName: 'NEW_PASSWORD_REQUIRED',
    Session: challenge.session,
    ChallengeResponses: { USERNAME: challenge.username, NEW_PASSWORD: password },
  })
  return tokens(response)
}

export async function refreshSession(config: CognitoConfig, refreshToken: string) {
  const response = await request(config, 'InitiateAuth', {
    AuthFlow: 'REFRESH_TOKEN_AUTH',
    AuthParameters: { REFRESH_TOKEN: refreshToken },
  })
  return tokens(response, refreshToken)
}

export async function revokeSession(config: CognitoConfig, refreshToken: string) {
  await request(config, 'RevokeToken', { Token: refreshToken })
}
