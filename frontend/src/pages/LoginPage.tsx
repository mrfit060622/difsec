import { useState, type FormEvent } from "react"
import { Brain } from "lucide-react"
import { useAuth } from "../lib/auth/AuthContext"
import { Button } from "../components/ui/Button"
import { Input, Label } from "../components/ui/Field"
import { Card } from "../components/ui/Card"

export function LoginPage() {
  const { login, error } = useAuth()
  const [username, setUsername] = useState("")
  const [password, setPassword] = useState("")
  const [isSubmitting, setIsSubmitting] = useState(false)

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    setIsSubmitting(true)
    await login(username, password)
    setIsSubmitting(false)
  }

  return (
    <div className="flex h-screen items-center justify-center bg-[var(--color-bg)] px-4">
      <Card className="w-full max-w-sm p-6">
        <div className="mb-6 flex items-center gap-2">
          <Brain className="size-6 text-[var(--color-accent)]" />
          <span className="text-base font-semibold">DifSec</span>
        </div>
        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <Label>Usuário</Label>
            <Input value={username} onChange={(e) => setUsername(e.target.value)} autoFocus required />
          </div>
          <div>
            <Label>Senha</Label>
            <Input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required />
          </div>
          {error && <p className="text-xs text-[var(--color-danger)]">{error}</p>}
          <Button type="submit" className="w-full" isLoading={isSubmitting}>
            Entrar
          </Button>
        </form>
      </Card>
    </div>
  )
}
