// T13 live check: a throwaway Jenkins with one dummy loopback-only admin and a freestyle job that publishes the happy
// JUnit fixture, built once at start-up.
import jenkins.model.Jenkins
import hudson.model.FreeStyleProject
import hudson.security.FullControlOnceLoggedInAuthorizationStrategy
import hudson.security.HudsonPrivateSecurityRealm
import hudson.tasks.Shell
import hudson.tasks.junit.JUnitResultArchiver

def j = Jenkins.get()
def realm = new HudsonPrivateSecurityRealm(false)
realm.createAccount("t13-admin", "t13-dummy-not-secret")
j.setSecurityRealm(realm)
def strategy = new FullControlOnceLoggedInAuthorizationStrategy()
strategy.setAllowAnonymousRead(false)
j.setAuthorizationStrategy(strategy)
j.setNumExecutors(1)
j.save()
def p = j.getItem("graph-release") ?: j.createProject(FreeStyleProject, "graph-release")
p.buildersList.clear()
p.buildersList.add(new Shell("cp /fixtures/happy.junit.xml report.xml && touch report.xml"))
p.publishersList.clear()
p.publishersList.add(new JUnitResultArchiver("report.xml"))
p.save()
p.scheduleBuild2(0)
